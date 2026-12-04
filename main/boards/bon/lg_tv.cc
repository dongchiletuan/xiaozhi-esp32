#include "lg_tv.h"

#include <arpa/inet.h>
#include <cJSON.h>
#include <esp_log.h>
#include <esp_random.h>
#include <esp_timer.h>
#include <esp_tls.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#include <lwip/sockets.h>

#include <cstdio>
#include <cstring>

#include "mcp_server.h"
#include "settings.h"

#define TAG "LgTv"

namespace {

int64_t NowMs() { return esp_timer_get_time() / 1000; }

// Goi dang ky "LG Remote App" (manifest ky san cua LG), giong cac thu vien
// mo nguon nhu aiowebostv / lgtv2. Bat dau ngay sau dau "{" cua payload.
constexpr char kManifestBody[] =
    R"("forcePairing":false,"manifest":{"appVersion":"1.1","manifestVersion":1,)"
    R"("permissions":["LAUNCH","LAUNCH_WEBAPP","APP_TO_APP","CLOSE","TEST_OPEN","TEST_PROTECTED",)"
    R"("CONTROL_AUDIO","CONTROL_DISPLAY","CONTROL_INPUT_JOYSTICK","CONTROL_INPUT_MEDIA_RECORDING",)"
    R"("CONTROL_INPUT_MEDIA_PLAYBACK","CONTROL_INPUT_TV","CONTROL_POWER","CONTROL_TV_SCREEN",)"
    R"("READ_APP_STATUS","READ_CURRENT_CHANNEL","READ_INPUT_DEVICE_LIST","READ_NETWORK_STATE",)"
    R"("READ_RUNNING_APPS","READ_TV_CHANNEL_LIST","WRITE_NOTIFICATION_TOAST","READ_POWER_STATE",)"
    R"("READ_COUNTRY_INFO","CONTROL_INPUT_TEXT","CONTROL_MOUSE_AND_KEYBOARD","READ_INSTALLED_APPS",)"
    R"("READ_SETTINGS"],)"
    R"("signatures":[{"signature":"eyJhbGdvcml0aG0iOiJSU0EtU0hBMjU2Iiwia2V5SWQiOiJ0ZXN0LXNpZ25pbm)"
    R"(ctY2VydCIsInNpZ25hdHVyZVZlcnNpb24iOjF9.hrVRgjCwXVvE2OOSpDZ58hR)"
    R"(+59aFNwYDyjQgKk3auukd7pcegmE2CzPCa0bJ0ZsRAcKkCTJrWo5iDzNhMBWRy)"
    R"(aMOv5zWSrthlf7G128qvIlpMT0YNY+n/FaOHE73uLrS/g7swl3/qH/BGFG2Hu4)"
    R"(RlL48eb3lLKqTt2xKHdCs6Cd4RMfJPYnzgvI4BNrFUKsjkcu+WD4OO2A27Pq1n)"
    R"(50cMchmcaXadJhGrOqH5YmHdOCj5NSHzJYrsW0HPlpuAx/ECMeIZYDh6RMqaFM)"
    R"(2DXzdKX9NmmyqzJ3o/0lkk/N97gfVRLW5hA29yeAwaCViZNCP8iC9aO0q9fQoj)"
    R"(oa7NQnAtw==","signatureVersion":1}],)"
    R"("signed":{"appId":"com.lge.test","created":"20140509",)"
    R"("localizedAppNames":{"":"LG Remote App","ko-KR":"리모컨 앱",)"
    R"("zxx-XX":"ЛГ Rэмotэ AПП"},)"
    R"("localizedVendorNames":{"":"LG Electronics"},)"
    R"("permissions":["TEST_SECURE","CONTROL_INPUT_TEXT","CONTROL_MOUSE_AND_KEYBOARD",)"
    R"("READ_INSTALLED_APPS","READ_LGE_SDX","READ_NOTIFICATIONS","SEARCH","WRITE_SETTINGS",)"
    R"("WRITE_NOTIFICATION_ALERT","CONTROL_POWER","READ_CURRENT_CHANNEL","READ_RUNNING_APPS",)"
    R"("READ_UPDATE_INFO","UPDATE_FROM_REMOTE_APP","READ_LGE_TV_INPUT_EVENTS","READ_TV_CURRENT_TIME"],)"
    R"("serial":"2f930e2d2cfe083771f68e4fe7bb07","vendorId":"com.lge"}},"pairingType":"PROMPT"}})";

// WebSocket client toi gian (ws:// hoac wss:// khong kiem tra chung chi, vi tivi
// dung chung chi tu ky). Chi dung trong mang noi bo.
class WsClient {
public:
    ~WsClient() { Close(); }

    bool Open(const std::string& host, int port, bool tls, int timeout_ms) {
        Close();
        tls_ = esp_tls_init();
        if (tls_ == nullptr) return false;
        esp_tls_cfg_t cfg = {};
        cfg.timeout_ms = timeout_ms;
        cfg.is_plain_tcp = !tls;
        cfg.skip_common_name = true;
        if (esp_tls_conn_new_sync(host.c_str(), host.size(), port, &cfg, tls_) != 1) {
            ESP_LOGW(TAG, "connect %s:%d failed", host.c_str(), port);
            Close();
            return false;
        }
        esp_tls_get_conn_sockfd(tls_, &fd_);
        tls_mode_ = tls;

        std::string req = "GET / HTTP/1.1\r\nHost: " + host + ":" + std::to_string(port) +
                          "\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                          "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                          "Sec-WebSocket-Version: 13\r\n\r\n";
        if (!Write(req.data(), req.size())) {
            Close();
            return false;
        }
        int64_t deadline = NowMs() + timeout_ms;
        size_t end;
        while ((end = buf_.find("\r\n\r\n")) == std::string::npos) {
            int left = deadline - NowMs();
            if (left <= 0 || ReadSome(left) < 0) {
                Close();
                return false;
            }
        }
        bool ok = buf_.compare(0, 12, "HTTP/1.1 101") == 0;
        buf_.erase(0, end + 4);
        if (!ok) {
            ESP_LOGW(TAG, "websocket upgrade refused on port %d", port);
            Close();
        }
        return ok;
    }

    bool SendText(const std::string& s) {
        std::string f;
        f.push_back(static_cast<char>(0x81));
        size_t n = s.size();
        if (n < 126) {
            f.push_back(static_cast<char>(0x80 | n));
        } else if (n < 65536) {
            f.push_back(static_cast<char>(0x80 | 126));
            f.push_back(static_cast<char>(n >> 8));
            f.push_back(static_cast<char>(n & 0xff));
        } else {
            f.push_back(static_cast<char>(0x80 | 127));
            for (int i = 7; i >= 0; --i) f.push_back(static_cast<char>((uint64_t)n >> (8 * i)));
        }
        uint8_t mask[4];
        esp_fill_random(mask, sizeof(mask));
        f.append(reinterpret_cast<char*>(mask), 4);
        for (size_t i = 0; i < n; ++i) f.push_back(static_cast<char>(s[i] ^ mask[i % 4]));
        return Write(f.data(), f.size());
    }

    bool RecvText(std::string& out, int timeout_ms) {
        int64_t deadline = NowMs() + timeout_ms;
        std::string msg;
        while (true) {
            if (buf_.size() >= 2) {
                uint8_t b0 = buf_[0], b1 = buf_[1];
                size_t len = b1 & 0x7f, hdr = 2;
                bool have = true;
                if (len == 126) {
                    have = buf_.size() >= 4;
                    if (have) len = ((uint8_t)buf_[2] << 8) | (uint8_t)buf_[3];
                    hdr = 4;
                } else if (len == 127) {
                    have = buf_.size() >= 10;
                    if (have) {
                        len = 0;
                        for (int i = 2; i < 10; ++i) len = (len << 8) | (uint8_t)buf_[i];
                    }
                    hdr = 10;
                }
                size_t mask_len = (b1 & 0x80) ? 4 : 0;
                if (have && buf_.size() >= hdr + mask_len + len) {
                    std::string payload = buf_.substr(hdr + mask_len, len);
                    if (mask_len) {
                        for (size_t i = 0; i < len; ++i) payload[i] ^= buf_[hdr + (i % 4)];
                    }
                    buf_.erase(0, hdr + mask_len + len);
                    int opcode = b0 & 0x0f;
                    if (opcode == 0x8) return false;  // close
                    if (opcode == 0x9) {               // ping -> pong
                        SendControl(0x8A, payload);
                        continue;
                    }
                    if (opcode == 0x1 || opcode == 0x0) {
                        msg += payload;
                        if (b0 & 0x80) {
                            out = std::move(msg);
                            return true;
                        }
                    }
                    continue;
                }
            }
            int left = deadline - NowMs();
            if (left <= 0 || ReadSome(left) < 0) return false;
        }
    }

    void Close() {
        if (tls_ != nullptr) {
            esp_tls_conn_destroy(tls_);
            tls_ = nullptr;
        }
        fd_ = -1;
        buf_.clear();
    }

private:
    esp_tls_t* tls_ = nullptr;
    int fd_ = -1;
    bool tls_mode_ = false;
    std::string buf_;

    bool Write(const void* data, size_t n) {
        size_t off = 0;
        int64_t deadline = NowMs() + 5000;
        while (off < n) {
            int r = esp_tls_conn_write(tls_, static_cast<const char*>(data) + off, n - off);
            if (r == ESP_TLS_ERR_SSL_WANT_READ || r == ESP_TLS_ERR_SSL_WANT_WRITE) {
                if (NowMs() > deadline) return false;
                vTaskDelay(pdMS_TO_TICKS(10));
                continue;
            }
            if (r <= 0) return false;
            off += r;
        }
        return true;
    }

    void SendControl(uint8_t opcode_byte, const std::string& payload) {
        std::string f;
        f.push_back(static_cast<char>(opcode_byte));
        size_t n = payload.size() < 125 ? payload.size() : 125;
        f.push_back(static_cast<char>(0x80 | n));
        uint8_t mask[4];
        esp_fill_random(mask, sizeof(mask));
        f.append(reinterpret_cast<char*>(mask), 4);
        for (size_t i = 0; i < n; ++i) f.push_back(static_cast<char>(payload[i] ^ mask[i % 4]));
        Write(f.data(), f.size());
    }

    // Doc them du lieu vao buf_. Tra ve so byte (0 = thu lai), -1 = loi/het gio.
    int ReadSome(int timeout_ms) {
        bool pending = tls_mode_ && esp_tls_get_bytes_avail(tls_) > 0;
        if (!pending) {
            fd_set rfds;
            FD_ZERO(&rfds);
            FD_SET(fd_, &rfds);
            struct timeval tv = {timeout_ms / 1000, (timeout_ms % 1000) * 1000};
            if (select(fd_ + 1, &rfds, nullptr, nullptr, &tv) <= 0) return -1;
        }
        char tmp[1024];
        int r = esp_tls_conn_read(tls_, tmp, sizeof(tmp));
        if (r == ESP_TLS_ERR_SSL_WANT_READ || r == ESP_TLS_ERR_SSL_WANT_WRITE) return 0;
        if (r <= 0) return -1;
        buf_.append(tmp, r);
        return r;
    }
};

// Tim tivi LG trong mang bang SSDP. Tra ve dia chi IP hoac chuoi rong.
std::string DiscoverTv() {
    int s = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (s < 0) return "";
    struct timeval tv = {0, 300 * 1000};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    struct sockaddr_in dst = {};
    dst.sin_family = AF_INET;
    dst.sin_port = htons(1900);
    dst.sin_addr.s_addr = inet_addr("239.255.255.250");
    const char* msg =
        "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
        "MX: 2\r\nST: urn:lge-com:service:webos-second-screen:1\r\n\r\n";
    std::string found;
    int64_t deadline = NowMs() + 3500;
    int64_t next_send = 0;
    while (found.empty() && NowMs() < deadline) {
        if (NowMs() >= next_send) {
            sendto(s, msg, strlen(msg), 0, reinterpret_cast<sockaddr*>(&dst), sizeof(dst));
            next_send = NowMs() + 1000;
        }
        char buf[512];
        struct sockaddr_in from = {};
        socklen_t from_len = sizeof(from);
        int r = recvfrom(s, buf, sizeof(buf) - 1, 0, reinterpret_cast<sockaddr*>(&from), &from_len);
        if (r > 0) {
            buf[r] = 0;
            if (strcasestr(buf, "webos") != nullptr || strcasestr(buf, "lge") != nullptr) {
                found = inet_ntoa(from.sin_addr);
            }
        }
    }
    close(s);
    ESP_LOGI(TAG, "SSDP discovery: %s", found.empty() ? "no TV" : found.c_str());
    return found;
}

std::string JsonStr(cJSON* obj, const char* key) {
    cJSON* v = cJSON_GetObjectItem(obj, key);
    return cJSON_IsString(v) ? v->valuestring : "";
}

}  // namespace

struct LgTv::Job {
    LgTv* tv = nullptr;
    std::vector<std::pair<std::string, std::string>> requests;
    SemaphoreHandle_t done = xSemaphoreCreateBinary();
    std::mutex m;
    bool finished = false;
    std::string result;

    ~Job() { vSemaphoreDelete(done); }

    void Finish(const std::string& r) {
        std::lock_guard<std::mutex> lock(m);
        if (finished) return;
        finished = true;
        result = r;
        xSemaphoreGive(done);
    }
};

LgTv::LgTv() {
    Settings s("lgtv");
    ip_ = s.GetString("ip");
    mac_ = s.GetString("mac");
    key_ = s.GetString("key");
}

void LgTv::Save() {
    Settings s("lgtv", true);
    s.SetString("ip", ip_);
    s.SetString("mac", mac_);
    s.SetString("key", key_);
}

void LgTv::JobTask(void* arg) {
    {
        auto* holder = static_cast<std::shared_ptr<Job>*>(arg);
        std::shared_ptr<Job> job = *holder;
        delete holder;
        job->tv->RunJob(job);
        job->Finish("done");
    }
    vTaskDelete(nullptr);
}

std::string LgTv::Run(std::vector<std::pair<std::string, std::string>> requests, int wait_ms) {
    auto job = std::make_shared<Job>();
    job->tv = this;
    job->requests = std::move(requests);
    auto* holder = new std::shared_ptr<Job>(job);
    if (xTaskCreate(JobTask, "lgtv", 10240, holder, 4, nullptr) != pdPASS) {
        delete holder;
        return "Bon is low on memory and could not talk to the TV right now.";
    }
    if (xSemaphoreTake(job->done, pdMS_TO_TICKS(wait_ms)) != pdTRUE) {
        return "Still talking to the TV; the command may take a few more seconds.";
    }
    std::lock_guard<std::mutex> lock(job->m);
    return job->result;
}

void LgTv::RunJob(const std::shared_ptr<Job>& job) {
    std::lock_guard<std::mutex> lock(mutex_);
    WsClient ws;
    auto open = [&ws](const std::string& host) {
        return ws.Open(host, 3001, true, 4000) || ws.Open(host, 3000, false, 3000);
    };

    std::string ip = ip_;
    bool connected = !ip.empty() && open(ip);
    if (!connected) {
        std::string found = DiscoverTv();
        if (!found.empty() && open(found)) {
            ip = found;
            connected = true;
        }
    }
    if (!connected) {
        job->Finish("Bon could not find the LG TV on the home Wi-Fi. The TV is probably off "
                    "(use self.tv.turn_on to switch it on) or on a different network.");
        return;
    }
    if (ip != ip_) {
        ip_ = ip;
        Save();
    }

    // Dang ky. Neu chua co khoa, tivi hien hop thoai xin phep.
    std::string reg = "{\"type\":\"register\",\"id\":\"reg0\",\"payload\":{";
    if (!key_.empty()) reg += "\"client-key\":\"" + key_ + "\",";
    reg += kManifestBody;
    if (!ws.SendText(reg)) {
        job->Finish("The TV closed the connection.");
        return;
    }
    int64_t deadline = NowMs() + 6000;
    bool prompted = false;
    while (true) {
        std::string msg;
        int left = deadline - NowMs();
        if (left <= 0 || !ws.RecvText(msg, left)) {
            job->Finish(prompted ? "The permission prompt on the TV was not accepted in time. "
                                   "Ask the user to try again and press OK on the TV."
                                 : "The TV did not answer.");
            return;
        }
        cJSON* root = cJSON_Parse(msg.c_str());
        if (root == nullptr) continue;
        std::string type = JsonStr(root, "type");
        cJSON* payload = cJSON_GetObjectItem(root, "payload");
        if (type == "registered") {
            std::string k = JsonStr(payload, "client-key");
            if (!k.empty() && k != key_) {
                key_ = k;
                Save();
            }
            cJSON_Delete(root);
            break;
        }
        if (type == "response" && JsonStr(payload, "pairingType") == "PROMPT") {
            prompted = true;
            deadline = NowMs() + 60000;
            job->Finish("The TV is now showing a permission request from Bon. Ask the user to "
                        "press OK (Accept) on the TV remote. Bon will finish the command by "
                        "itself once it is accepted. This is only needed the first time.");
        } else if (type == "error") {
            std::string err = JsonStr(root, "error");
            cJSON_Delete(root);
            if (!key_.empty()) {  // khoa cu khong con hop le -> lan sau xin lai
                key_.clear();
                Save();
            }
            job->Finish("The TV refused Bon (" + err + "). Ask the user to try again and "
                        "accept the permission prompt on the TV.");
            return;
        }
        cJSON_Delete(root);
    }

    // Hoc dia chi MAC de lan sau bat tivi bang Wake-on-LAN.
    if (mac_.empty() &&
        ws.SendText(R"({"id":"info","type":"request","uri":"ssap://com.webos.service.connectionmanager/getinfo"})")) {
        std::string msg;
        int64_t until = NowMs() + 3000;
        while (NowMs() < until && ws.RecvText(msg, until - NowMs())) {
            cJSON* root = cJSON_Parse(msg.c_str());
            if (root == nullptr) continue;
            if (JsonStr(root, "id") == "info") {
                cJSON* payload = cJSON_GetObjectItem(root, "payload");
                std::string macs;
                for (const char* k : {"wifiInfo", "wiredInfo"}) {
                    std::string m = JsonStr(cJSON_GetObjectItem(payload, k), "macAddress");
                    if (!m.empty()) macs += (macs.empty() ? "" : ",") + m;
                }
                if (!macs.empty()) {
                    mac_ = macs;
                    Save();
                    ESP_LOGI(TAG, "TV MAC: %s", mac_.c_str());
                }
                cJSON_Delete(root);
                break;
            }
            cJSON_Delete(root);
        }
    }

    std::string errors;
    for (size_t i = 0; i < job->requests.size(); ++i) {
        const auto& [uri, payload] = job->requests[i];
        std::string id = "r" + std::to_string(i);
        std::string req = "{\"id\":\"" + id + "\",\"type\":\"request\",\"uri\":\"ssap://" + uri +
                          "\",\"payload\":" + payload + "}";
        if (!ws.SendText(req)) {
            errors = "The TV closed the connection.";
            break;
        }
        std::string msg;
        int64_t until = NowMs() + 4000;
        while (NowMs() < until && ws.RecvText(msg, until - NowMs())) {
            cJSON* root = cJSON_Parse(msg.c_str());
            if (root == nullptr) continue;
            bool mine = JsonStr(root, "id") == id;
            if (mine && JsonStr(root, "type") == "error") {
                errors = "TV error: " + JsonStr(root, "error");
            } else if (mine) {
                cJSON* rv = cJSON_GetObjectItem(cJSON_GetObjectItem(root, "payload"), "returnValue");
                if (cJSON_IsFalse(rv)) {
                    errors = "TV error: " + JsonStr(cJSON_GetObjectItem(root, "payload"), "errorText");
                }
            }
            cJSON_Delete(root);
            if (mine) break;
        }
        if (!errors.empty()) break;
        if (i + 1 < job->requests.size()) vTaskDelay(pdMS_TO_TICKS(150));
    }
    job->Finish(errors.empty() ? "done" : errors);
}

std::string LgTv::TurnOn() {
    Settings s("lgtv");
    std::string macs = s.GetString("mac");
    if (macs.empty()) {
        return "Bon does not know the TV's network address yet. Ask the user to turn the TV on "
               "with the remote once, then ask Bon to do something with the TV (for example "
               "turn the volume down) so Bon can learn it. After that Bon can switch the TV on.";
    }
    int sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    if (sock < 0) return "Network error.";
    int yes = 1;
    setsockopt(sock, SOL_SOCKET, SO_BROADCAST, &yes, sizeof(yes));
    struct sockaddr_in dst = {};
    dst.sin_family = AF_INET;
    dst.sin_port = htons(9);
    dst.sin_addr.s_addr = htonl(INADDR_BROADCAST);

    int sent = 0;
    size_t start = 0;
    while (start < macs.size()) {
        size_t end = macs.find(',', start);
        std::string m = macs.substr(start, end == std::string::npos ? std::string::npos : end - start);
        start = end == std::string::npos ? macs.size() : end + 1;
        unsigned int b[6];
        if (sscanf(m.c_str(), "%x:%x:%x:%x:%x:%x", &b[0], &b[1], &b[2], &b[3], &b[4], &b[5]) != 6) {
            continue;
        }
        uint8_t pkt[102];
        memset(pkt, 0xff, 6);
        for (int i = 0; i < 16; ++i) {
            for (int j = 0; j < 6; ++j) pkt[6 + i * 6 + j] = static_cast<uint8_t>(b[j]);
        }
        for (int k = 0; k < 3; ++k) {
            if (sendto(sock, pkt, sizeof(pkt), 0, reinterpret_cast<sockaddr*>(&dst), sizeof(dst)) > 0) {
                sent++;
            }
            vTaskDelay(pdMS_TO_TICKS(50));
        }
    }
    close(sock);
    if (sent == 0) return "Bon could not send the wake-up signal to the TV.";
    return "Wake-up signal sent. The TV should turn on in about 5-10 seconds. If it does not, "
           "the TV setting 'Turn on via Wi-Fi' may be off.";
}

void LgTv::RegisterTools() {
    auto& mcp = McpServer::GetInstance();

    mcp.AddTool(
        "self.tv.turn_on",
        "Turn ON the family's LG TV in the living room ('bat tivi', 'mo tivi', 'bat TV len').",
        PropertyList(), [this](const PropertyList&) -> ToolResult { return TurnOn(); });

    mcp.AddTool(
        "self.tv.turn_off",
        "Turn OFF the family's LG TV in the living room ('tat tivi', 'tat TV').",
        PropertyList(), [this](const PropertyList&) -> ToolResult {
            return Run({{"system/turnOff", "{}"}}, 8000);
        });

    mcp.AddTool(
        "self.tv.volume",
        "Change the LG TV's sound ('tang am luong tivi', 'van nho tivi', 'tat tieng tivi').\n"
        "action: up | down | mute | unmute\n"
        "steps: how many volume steps for up/down (default 3)",
        PropertyList({
            Property("action", kPropertyTypeString),
            Property("steps", kPropertyTypeInteger, 3, 1, 15),
        }),
        [this](const PropertyList& p) -> ToolResult {
            std::string a = p["action"].value<std::string>();
            int steps = p["steps"].value<int>();
            std::vector<std::pair<std::string, std::string>> reqs;
            if (a == "up" || a == "down") {
                for (int i = 0; i < steps; ++i) {
                    reqs.push_back({a == "up" ? "audio/volumeUp" : "audio/volumeDown", "{}"});
                }
            } else if (a == "mute" || a == "unmute") {
                reqs.push_back({"audio/setMute", a == "mute" ? R"({"mute":true})" : R"({"mute":false})"});
            } else {
                return std::unexpected("action must be up, down, mute or unmute");
            }
            return Run(std::move(reqs), 10000);
        });
}
