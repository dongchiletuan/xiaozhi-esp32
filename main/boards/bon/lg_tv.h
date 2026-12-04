#pragma once

// Dieu khien tivi LG webOS qua mang Wi-Fi trong nha (SSAP websocket + Wake-on-LAN).
// Lan dau tivi hien hop thoai xin phep, nguoi dung bam dong y bang remote;
// khoa (client-key), dia chi IP va MAC cua tivi duoc luu vao NVS.

#include <memory>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

class LgTv {
public:
    LgTv();
    void RegisterTools();

    struct Job;

private:
    std::mutex mutex_;
    std::string ip_;
    std::string mac_;
    std::string key_;

    void Save();
    static void JobTask(void* arg);
    void RunJob(const std::shared_ptr<Job>& job);
    // Chay mot job tren task rieng va doi toi da wait_ms. Tra ve ket qua (rong = OK).
    std::string Run(std::vector<std::pair<std::string, std::string>> requests, int wait_ms);
    std::string TurnOn();
};
