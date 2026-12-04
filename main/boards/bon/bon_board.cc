// ===== Board "bon": robot Bon cua gia dinh anh Tuan =====
// Giong bread-compact-wifi-128x64, them:
//   - Cam bien cham TTP223 o GPIO17
//   - 2 banh xe (TC1508A, GPIO10-13) dieu khien bang giong noi
//   - Cam bien ToF chong roi mep ban (chung I2C voi OLED)
#include "wifi_board.h"
#include "codecs/no_audio_codec.h"
#include "lg_tv.h"
#include "display/oled_display.h"
#include "application.h"
#include "button.h"
#include "config.h"
#include "led/single_led.h"
#include "mcp_server.h"
#include "bon_robot.h"
#include "bon_display.h"

#include <esp_log.h>
#include <driver/i2c_master.h>
#include <esp_lcd_panel_ops.h>
#include <esp_lcd_panel_vendor.h>

#define TAG "BonBoard"

class BonBoard : public WifiBoard {
private:
    i2c_master_bus_handle_t i2c_bus_;
    esp_lcd_panel_io_handle_t panel_io_ = nullptr;
    esp_lcd_panel_handle_t panel_ = nullptr;
    Display* display_ = nullptr;
    Button boot_button_;
    Button touch_button_;
    BonRobot* robot_ = nullptr;
    BonDisplay* face_display_ = nullptr;   // null neu man hinh khong khoi dong duoc

    void InitializeI2c() {
        i2c_master_bus_config_t bus_config = {
            .i2c_port = (i2c_port_t)0,
            .sda_io_num = DISPLAY_SDA_PIN,
            .scl_io_num = DISPLAY_SCL_PIN,
            .clk_source = I2C_CLK_SRC_DEFAULT,
            .glitch_ignore_cnt = 7,
            .intr_priority = 0,
            .trans_queue_depth = 0,
            .flags = {
                .enable_internal_pullup = 1,
            },
        };
        ESP_ERROR_CHECK(i2c_new_master_bus(&bus_config, &i2c_bus_));
    }

    void InitializeSsd1306Display() {
        esp_lcd_panel_io_i2c_config_t io_config = {
            .dev_addr = 0x3C,
            .scl_speed_hz = 400 * 1000,
            .control_phase_bytes = 1,
            .dc_bit_offset = 6,
            .lcd_cmd_bits = 8,
            .lcd_param_bits = 8,
            .on_color_trans_done = nullptr,
            .user_ctx = nullptr,
            .flags = {
                .dc_low_on_data = 0,
                .disable_control_phase = 0,
            },
        };
        ESP_ERROR_CHECK(esp_lcd_new_panel_io_i2c(i2c_bus_, &io_config, &panel_io_));

        esp_lcd_panel_dev_config_t panel_config = {};
        panel_config.reset_gpio_num = GPIO_NUM_NC;
        panel_config.bits_per_pixel = 1;
        esp_lcd_panel_ssd1306_config_t ssd1306_config = {
            .height = static_cast<uint8_t>(DISPLAY_HEIGHT),
        };
        panel_config.vendor_config = &ssd1306_config;
        ESP_ERROR_CHECK(esp_lcd_new_panel_ssd1306(panel_io_, &panel_config, &panel_));

        ESP_ERROR_CHECK(esp_lcd_panel_reset(panel_));
        if (esp_lcd_panel_init(panel_) != ESP_OK) {
            ESP_LOGE(TAG, "Failed to initialize display");
            display_ = new NoDisplay();
            return;
        }
        ESP_ERROR_CHECK(esp_lcd_panel_invert_color(panel_, false));
        ESP_ERROR_CHECK(esp_lcd_panel_disp_on_off(panel_, true));

        face_display_ = new BonDisplay(panel_io_, panel_, DISPLAY_WIDTH, DISPLAY_HEIGHT,
                                       DISPLAY_MIRROR_X, DISPLAY_MIRROR_Y);
        display_ = face_display_;
    }

    void InitializeButtons() {
        boot_button_.OnClick([this]() {
            auto& app = Application::GetInstance();
            if (app.GetDeviceState() == kDeviceStateStarting) {
                EnterWifiConfigMode();
                return;
            }
            app.ToggleChatState();
        });

        // Cham vao Bon: luon dung banh xe truoc (an toan cho be)
        touch_button_.OnPressDown([this]() {
            if (robot_ && robot_->IsMoving()) {
                robot_->Stop();
            }
        });
        // Cham nhanh 1 cai: bat dau / ket thuc tro chuyen (giong nut BOOT)
        touch_button_.OnClick([this]() {
            Application::GetInstance().ToggleChatState();
        });
        // Giu tay tren dau Bon ~1 giay ("xoa dau"): Bon vui ve len tieng
        touch_button_.OnLongPress([this]() {
            auto& app = Application::GetInstance();
            if (display_) display_->SetEmotion("loving");
            if (app.GetDeviceState() == kDeviceStateIdle) {
                app.WakeWordInvoke("Bon ơi, mình đang xoa đầu Bon đó");
            }
        });
    }

    // Lenh giong noi: "Bon nhay mat di", "Bon chop mat", "Bon lam mat buon"...
    void InitializeFaceTool() {
        McpServer::GetInstance().AddTool(
            "self.bon.make_face",
            "Make a facial expression with Bon's eyes on its screen. Use when the user asks Bon "
            "to make a face, e.g. 'nhay mat' (winking), 'chop mat' (blink), 'cuoi' (happy), "
            "'cuoi to' (laughing), 'lam mat buon' (sad), 'khoc' (crying), 'gian' (angry), "
            "'ngac nhien' (surprised), 'hoang hot' (shocked), 'buon ngu' (sleepy), "
            "'suy nghi' (thinking), 'ngau' (cool), 'ngai' (embarrassed), 'tinh nghich' (silly), "
            "'yeu thuong' (loving).\n"
            "expression: neutral | happy | laughing | loving | sad | crying | angry | surprised | "
            "shocked | sleepy | thinking | confused | winking | cool | embarrassed | silly | blink\n"
            "duration_ms: how long to hold the face (default 3000)",
            PropertyList({
                Property("expression", kPropertyTypeString),
                Property("duration_ms", kPropertyTypeInteger, 3000, 500, 10000),
            }),
            [this](const PropertyList& p) -> ToolResult {
                if (!face_display_ || !face_display_->ShowExpression(p["expression"].value<std::string>(),
                                          p["duration_ms"].value<int>())) {
                    return std::unexpected("Unknown expression or no screen");
                }
                return true;
            });
    }

public:
    BonBoard() :
        boot_button_(BOOT_BUTTON_GPIO),
        touch_button_(TOUCH_GPIO, true, 1000, 0) {   // TTP223: cham = muc CAO
        InitializeI2c();
        InitializeSsd1306Display();
        InitializeButtons();
        robot_ = new BonRobot(i2c_bus_);
        InitializeFaceTool();
        static LgTv tv;
        tv.RegisterTools();
    }

    virtual Led* GetLed() override {
        static SingleLed led(BUILTIN_LED_GPIO);
        return &led;
    }

    virtual AudioCodec* GetAudioCodec() override {
        static NoAudioCodecSimplex audio_codec(AUDIO_INPUT_SAMPLE_RATE, AUDIO_OUTPUT_SAMPLE_RATE,
            AUDIO_I2S_SPK_GPIO_BCLK, AUDIO_I2S_SPK_GPIO_LRCK, AUDIO_I2S_SPK_GPIO_DOUT,
            AUDIO_I2S_MIC_GPIO_SCK, AUDIO_I2S_MIC_GPIO_WS, AUDIO_I2S_MIC_GPIO_DIN);
        return &audio_codec;
    }

    virtual Display* GetDisplay() override {
        return display_;
    }
};

DECLARE_BOARD(BonBoard);
