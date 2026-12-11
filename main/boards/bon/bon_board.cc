// ===== Board "bon": robot Nhi (truoc day ten Bon) cua gia dinh anh Tuan =====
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
#include "settings.h"
#include "bon_robot.h"
#include "bon_display.h"

#include <esp_log.h>
#include <esp_timer.h>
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

    // ---- Xoa dau ----
    // Xoa dau tren cam bien TTP223 = giu tay >= 0,6 giay HOAC vuot nhieu cai lien tiep.
    // Cham 1 cai roi bo tay = bat/tat tro chuyen (doi 0,45 giay de chac khong phai vuot tiep).
    esp_timer_handle_t tap_timer_ = nullptr;
    int64_t last_press_ms_ = 0;
    int strokes_ = 0;               // so lan cham trong 1 lan vuot
    int64_t last_pat_ms_ = -100000;
    int64_t last_pat_talk_ms_ = -100000;

    static int64_t NowMs() { return esp_timer_get_time() / 1000; }

    // ---- Che do "bam de noi" (cho noi on ao: quan cafe, tiec...) ----
    // Bat: giu tay tren dau Nhi trong luc noi, bo tay ra la Nhi tra loi.
    // Nhi chi nghe dung khoang anh dang cham -> khong bi tieng on xung quanh lam roi.
    // Luu trong bo nho, tat may bat lai van giu.
    bool ptt_mode_ = false;
    bool ptt_talking_ = false;

    void SetPttMode(bool on, bool announce) {
        ptt_mode_ = on;
        Settings st("bon", true);
        st.SetBool("ptt", on);
        ESP_LOGI(TAG, "Che do bam de noi: %s", on ? "BAT" : "TAT");
        if (announce && display_) {
            Application::GetInstance().Schedule([this, on]() {
                display_->ShowNotification(on ? "Giu dau Nhi de noi" : "Goi Alo Nhi de noi", 4000);
            });
        }
    }

    void OnTapTimer() {
        // Het 0,45 giay ma khong cham them: day la cham 1 cai -> bat/tat tro chuyen
        if (strokes_ == 1 && NowMs() - last_pat_ms_ > 1500) {
            Application::GetInstance().ToggleChatState();
        }
        strokes_ = 0;
    }

    void HeadPat() {
        int64_t now = NowMs();
        if (now - last_pat_ms_ < 1500) return;      // dang vui roi, khong lap lai
        last_pat_ms_ = now;
        strokes_ = 0;
        esp_timer_stop(tap_timer_);
        ESP_LOGI(TAG, "Duoc xoa dau!");

        auto& app = Application::GetInstance();
        // 1. Mat ngay lap tuc: mat cuoi + ma hong 3 giay roi ve lai binh thuong
        app.Schedule([this]() {
            if (face_display_) face_display_->ShowExpression("loving", 3000);
            else if (display_) display_->SetEmotion("loving");
        });
        // 2. Lac lu nhe nhu em be duoc khen (chi khi dang dung yen tren ban)
        if (robot_) robot_->HappyWiggle();
        // 3. Noi mot cau vui (AI tu nghi theo tinh cach Nhi). Toi da 1 lan / 20 giay
        //    va chi khi Nhi dang ranh, de khong cat ngang luc Nhi dang noi / dang nghe.
        if (app.GetDeviceState() == kDeviceStateIdle && now - last_pat_talk_ms_ > 20000) {
            last_pat_talk_ms_ = now;
            app.WakeWordInvoke("Nhi ơi, có người đang xoa đầu Nhi đấy");
        }
    }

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
        // Giu nut BOOT 2 giay: bat/tat che do bam de noi (khi khong goi duoc bang giong)
        boot_button_.OnLongPress([this]() { SetPttMode(!ptt_mode_, true); });
        boot_button_.OnClick([this]() {
            auto& app = Application::GetInstance();
            if (app.GetDeviceState() == kDeviceStateStarting) {
                EnterWifiConfigMode();
                return;
            }
            app.ToggleChatState();
        });

        esp_timer_create_args_t targs = {};
        targs.callback = [](void* arg) { static_cast<BonBoard*>(arg)->OnTapTimer(); };
        targs.arg = this;
        targs.name = "tap_timer";
        ESP_ERROR_CHECK(esp_timer_create(&targs, &tap_timer_));

        // Cham vao Nhi: luon dung banh xe truoc (an toan cho be)
        touch_button_.OnPressDown([this]() {
            if (robot_ && robot_->IsMoving()) {
                robot_->Stop();
            }
            if (ptt_mode_) {                  // bam de noi: bat dau nghe ngay
                ptt_talking_ = true;
                Application::GetInstance().StartListening();
                return;
            }
            int64_t now = NowMs();
            strokes_ = (now - last_press_ms_ < 700) ? strokes_ + 1 : 1;
            last_press_ms_ = now;
            esp_timer_stop(tap_timer_);
            if (strokes_ >= 2) HeadPat();     // vuot 2 cai lien = xoa dau
        });
        // Bo tay sau 1 lan cham ngan: cho xem co vuot tiep khong
        touch_button_.OnPressUp([this]() {
            if (ptt_talking_) {               // bo tay ra: gui cau noi di, Nhi tra loi
                ptt_talking_ = false;
                Application::GetInstance().StopListening();
            }
        });
        touch_button_.OnClick([this]() {
            if (ptt_mode_) return;
            if (strokes_ == 1) {
                esp_timer_stop(tap_timer_);
                esp_timer_start_once(tap_timer_, 450 * 1000);
            }
        });
        // Giu tay tren dau Nhi 0,6 giay = xoa dau
        touch_button_.OnLongPress([this]() {
            if (!ptt_mode_) HeadPat();
        });
    }

    // Lenh giong noi: "Nhi nhay mat di", "Nhi chop mat", "Nhi lam mat buon"...
    void InitializePttTool() {
        Settings st("bon", false);
        ptt_mode_ = st.GetBool("ptt", false);
        McpServer::GetInstance().AddTool(
            "self.bon.set_noisy_mode",
            "Turn Nhi's push-to-talk 'noisy place' mode on or off. Use when the user says it is "
            "noisy or they are going out ('che do on ao', 'che do quan cafe', 'bam de noi', "
            "'Nhi nghe kem qua') -> enabled=true; 'tat che do on ao', 've nha roi' -> false. "
            "When on, the user holds a hand on Nhi's head while speaking and lets go when done "
            "(head pats are paused). Tell the user that in one short sentence.\n"
            "enabled: true | false",
            PropertyList({Property("enabled", kPropertyTypeBoolean)}),
            [this](const PropertyList& p) -> ToolResult {
                SetPttMode(p["enabled"].value<bool>(), true);
                return std::string("{\"noisy_mode\": ") + (ptt_mode_ ? "true" : "false") + "}";
            });
    }

    void InitializeFaceTool() {
        McpServer::GetInstance().AddTool(
            "self.bon.make_face",
            "Make a facial expression with Nhi's eyes on her screen. Use when the user asks Nhi "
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
        boot_button_(BOOT_BUTTON_GPIO, false, 2000, 0),
        touch_button_(TOUCH_GPIO, true, 600, 0) {   // TTP223: cham = muc CAO, giu 0,6 s = xoa dau
        InitializeI2c();
        InitializeSsd1306Display();
        InitializeButtons();
        robot_ = new BonRobot(i2c_bus_);
        InitializeFaceTool();
        InitializePttTool();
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
