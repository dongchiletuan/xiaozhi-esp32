// ===== Bo dieu khien chuyen dong cua robot Nhi (truoc day ten Bon) =====
// - 2 dong co N20 qua mach TC1508A (PWM 20 kHz, khoi dong mem)
// - Cam bien ToF goc 45 do duoi mui: chong roi mep ban + dung khi co vat can thap
// - Cac "cong cu MCP" de AI ra lenh bang giong noi: di toi, lui, re, nhay, dung
#ifndef _BON_ROBOT_H_
#define _BON_ROBOT_H_

#include <driver/i2c_master.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>

#include <atomic>
#include <string>
#include <vector>

#include "vl6180x.h"

class BonRobot {
public:
    enum Dir { kStop, kForward, kBackward, kLeft, kRight };

    explicit BonRobot(i2c_master_bus_handle_t i2c_bus);

    // Dung ngay lap tuc (an toan goi tu bat ky dau, vd. khi be cham vao Bon)
    void Stop();
    bool IsMoving() const { return moving_.load(); }

    // Lac lu nhe sang trai/phai khi duoc xoa dau (chi khi dung yen tren ban)
    void HappyWiggle();

private:
    struct Step {
        Dir dir;
        int speed;     // 0-100 %
        int ms;        // thoi gian
    };

    Vl6180x tof_;
    i2c_master_bus_handle_t i2c_bus_;
    std::atomic<bool> tof_ok_{false};
    // So lieu de tim loi cam bien (xem bang lenh "Nhi kiem tra cam bien")
    std::atomic<int> tof_errors_{0};      // so lan doc loi
    std::atomic<int> tof_recovered_{0};   // so lan tu sua duoc
    std::atomic<int> tof_resets_{0};      // so lan cam bien bi sut dien, tu khoi dong lai
    std::atomic<int> tof_mm_{-1};       // -1 = khong co vat (qua xa)
    std::atomic<int> baseline_mm_{23};  // khoang cach toi mat ban luc dung yen
    std::atomic<bool> moving_{false};
    std::atomic<bool> floor_found_{false};  // luc khoi dong co nhin thay mat ban khong
    std::string last_event_ = "none";   // none / edge / obstacle / tof_error

    SemaphoreHandle_t mutex_;
    SemaphoreHandle_t tof_mutex_;
    std::vector<Step> plan_;            // chuoi buoc dang cho chay
    bool plan_changed_ = false;
    TaskHandle_t task_ = nullptr;

    void InitMotors();
    void SetWheel(int in1, int in2, bool reversed, int speed_signed);
    void Drive(Dir dir, int speed);
    void CalibrateFloor();
    int ReadTof();                      // tra ve mm, -1 neu qua xa, -2 neu loi
    bool RecoverTof();                  // thu ket noi lai cam bien, true neu doc lai duoc
    std::string CheckReady(bool need_floor);   // "" = san sang chay, nguoc lai la ly do
    bool IsEdge(int mm) const;
    bool IsObstacle(int mm) const;
    void SetPlan(std::vector<Step> plan);
    void Task();
    void Notify(const char* text, const char* emotion);
    void RegisterTools();
    std::string StatusJson();
};

#endif // _BON_ROBOT_H_
