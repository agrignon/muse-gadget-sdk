"""Triggr BLE subscription buffering and admission, with no phone/device."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def run_cpp(code):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        (p / 'test.cpp').write_text(code)
        subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall', '-Wextra',
                        '-Werror', '-fsanitize=address,undefined',
                        '-I'+str(ROOT / 'components/muse'), str(p / 'test.cpp'),
                        '-o', str(p / 'test')], check=True)
        subprocess.run([str(p / 'test')], check=True)


class BleRelayTest(unittest.TestCase):
    def test_fragmentation_wrap_overflow_and_stale_callbacks(self):
        run_cpp(r'''
#include <cassert>
#include <string>
#include "muse_chat_ble_rx.h"
int main() {
    muse_chat_ble_rx rx{};
    auto gen=rx.reset();
    uint8_t out[1024]; int status; bool end;
    rx.feed(gen,200,nullptr,0,false);
    assert(rx.take(out,sizeof out,&status,&end)==0 && status==200 && !end);
    std::string expected;
    // Varying fragments cross both mailbox and NDJSON boundaries repeatedly.
    for (int i=0;i<2000;i++) {
        std::string part=std::to_string(i)+"\n";
        expected+=part;
        rx.feed(gen,0,(const uint8_t *)part.data(),part.size(),false);
        if (i%37==0) {
            size_t n=rx.take(out,19,&status,&end);
            assert(!status && !end && expected.substr(0,n)==std::string((char*)out,n));
            expected.erase(0,n);
        }
    }
    while (!expected.empty()) {
        auto n=rx.take(out,sizeof out,&status,&end);
        assert(n && expected.substr(0,n)==std::string((char*)out,n));
        expected.erase(0,n);
    }
    // Force ring wrap many times and compare every byte.
    std::string block(900,'x');
    for(int i=0;i<200;i++) {
        rx.feed(gen,0,(const uint8_t*)block.data(),block.size(),false);
        auto n=rx.take(out,sizeof out,&status,&end);
        assert(n==block.size() && std::string((char*)out,n)==block);
    }
    auto old=gen; gen=rx.reset();
    rx.feed(old,-1,nullptr,0,true);
    rx.feed(old,200,(const uint8_t*)"stale",5,false);
    assert(!rx.take(out,sizeof out,&status,&end) && status==0 && !end);
    std::string full(muse_chat_ble_rx::capacity,'a');
    rx.feed(gen,200,(const uint8_t*)full.data(),full.size(),false);
    rx.feed(gen,0,(const uint8_t*)"!",1,false);
    assert(!rx.take(out,sizeof out,&status,&end) && status==-1 && end);
    gen=rx.reset(); rx.feed(gen,403,nullptr,0,false);
    assert(!rx.take(out,sizeof out,&status,&end) && status==-1 && end);
    gen=rx.reset(); rx.feed(gen,200,(const uint8_t*)"end",3,true);
    assert(rx.take(out,2,&status,&end)==2 && status==200 && !end);
    assert(rx.take(out,2,&status,&end)==1 && end);
    gen=rx.reset(); rx.feed(gen,-3,nullptr,0,true);
    assert(!rx.take(out,sizeof out,&status,&end) && status==-1 && end);
}
''')

    def test_waits_for_subscription_and_registration_or_fails_without_send(self):
        src = (ROOT / 'components/muse/muse_chat_session.cpp').read_text()
        fn = src.split('static bool ensure_ble_connected(void)',1)[1].split('\n#endif',1)[0]
        run_cpp(r'''
#include <cassert>
#include <cstdint>
#define ESP_LOGI(...) ((void)0)
#define NOISE_CTRL_REQ_WAIT_OPEN_MS 10000
#define pdMS_TO_TICKS(x) (x)
static bool connected, configured, open_ok, poll_ok, registered, s_connected;
static int http, asks, opens, cancelled, polls;
static int64_t clock_us;
struct stream_t {int status;} sub;
static struct {int64_t sub_id;} s_conn;
static bool mg_ble_connected(){return connected;}
static bool muse_hatch_configured(){return configured;}
static void noise_ctrl_user_action(){asks++;}
static bool open_subscription(){opens++;s_conn.sub_id=7;return open_ok;}
static int64_t now_us(){return clock_us;}
static bool poll_ble_subscription(){polls++;sub.status=http;return poll_ok;}
static stream_t *find_stream(int64_t id){assert(id==7);return &sub;}
static const char *noise_ctrl_registered_device_id(){return registered?"gadget-1":nullptr;}
static void vTaskDelay(int ms){clock_us+=ms*1000;}
static void disconnect(const char *){cancelled++;s_connected=false;}
''' + 'static bool ensure_ble_connected(void)' + fn + r'''
static void reset(){connected=configured=open_ok=poll_ok=registered=true;http=200;
 asks=opens=cancelled=polls=0;clock_us=0;s_connected=false;}
int main(){
 reset();assert(ensure_ble_connected() && asks==1 && opens==1 && polls==1 && !cancelled);
 reset();connected=false;assert(!ensure_ble_connected() && !opens);
 reset();configured=false;assert(!ensure_ble_connected() && !opens);
 reset();open_ok=false;assert(!ensure_ble_connected() && opens==1 && !cancelled);
 reset();poll_ok=false;assert(!ensure_ble_connected() && cancelled==1 && !s_connected);
 reset();http=0;assert(!ensure_ble_connected() && clock_us==10000000 && cancelled==1);
 reset();registered=false;assert(!ensure_ble_connected() && clock_us==10000000 && cancelled==1);
}
''')

    def test_real_bridge_callbacks_cancellation_and_body_failure(self):
        src = (ROOT / 'components/muse/muse_chat_session.cpp').read_text()
        bridge = src.split('static void ble_subscription_response(', 1)[1].split('\n#endif', 1)[0]
        poll = src.split('static bool poll_ble_subscription(void)\n{', 1)[1].split('\n#endif', 1)[0]
        run_cpp(r'''
#include <cassert>
#include <string>
#include "muse_chat_ble_rx.h"
#define ESP_LOGI(...) ((void)0)
#define portMAX_DELAY 0
using SemaphoreHandle_t=int;
static muse_chat_ble_rx rx;
static muse_chat_ble_rx *s_ble_sub_rx=&rx;
static SemaphoreHandle_t s_ble_sub_lock=1;
static void xSemaphoreTake(int,int){} static void xSemaphoreGive(int){}
enum {K_NONE,K_SUB};
struct stream_t {int64_t id;int kind,status,msg;size_t len;bool overflow;};
static stream_t s_streams[2];
static struct {int64_t sub_id;} s_conn;
static bool s_connected=true, phone=true, send_ok=true, open_ok=true;
static int64_t next_id=7, cancelled;
using cb_t=void(*)(void*,int,const uint8_t*,size_t,bool);
static cb_t callback;static void *context;
static std::string sent, received;
static bool mg_ble_connected(){return phone;}
static void shrink_line(stream_t*){}
static void noise_ctrl_req_cancel(int64_t id){cancelled=id;}
static int64_t noise_ctrl_req_open(const char *verb,const char *path,const char *const *headers,
                                  bool end,cb_t cb,void *ctx){
 assert(!strcmp(verb,"POST") && !strcmp(path,"/chat/subscribe") && !end);
 assert(!strcmp(headers[5],"musegadget"));
 callback=cb;context=ctx;return open_ok?next_id++:0;
}
static bool noise_ctrl_req_send(int64_t,const void *body,size_t n,bool end,int){
 assert(end);sent.assign((const char*)body,n);return send_ok;
}
static stream_t *find_stream(int64_t id){for(auto &s:s_streams)if(s.kind!=K_NONE&&s.id==id)return &s;return nullptr;}
struct ConstByteSpan {const uint8_t *p;size_t n;ConstByteSpan(const uint8_t *p_,size_t n_):p(p_),n(n_) {}};
static void stream_data(stream_t*,ConstByteSpan b){received.append((const char*)b.p,b.n);}
''' + 'static void ble_subscription_response(' + bridge +
                'static bool poll_ble_subscription(void)\n{' + poll + r'''
int main(){
 s_conn.sub_id=open_ble_subscription("{\"session_id\":\"same-chat\"}");
 assert(s_conn.sub_id==7 && sent=="{\"session_id\":\"same-chat\"}");
 auto old=context;
 callback(context,200,(const uint8_t*)"one\n",4,false);
 callback(context,0,(const uint8_t*)"two\n",4,false);
 assert(poll_ble_subscription() && received=="one\ntwo\n" && find_stream(7)->status==200);
 cancel_ble_subscription();assert(cancelled==7);
 s_streams[0].kind=K_NONE;
 s_conn.sub_id=open_ble_subscription("{}");assert(s_conn.sub_id==8);
 received.clear();callback(old,-1,nullptr,0,true);
 callback(old,0,(const uint8_t*)"stale",5,false);
 assert(poll_ble_subscription() && received.empty());
 callback(context,403,nullptr,0,false);assert(!poll_ble_subscription());
 cancel_ble_subscription();s_streams[0].kind=K_NONE;
 send_ok=false;assert(!open_ble_subscription("{}") && cancelled==9);
 callback(context,200,(const uint8_t*)"late",4,false);
 uint8_t byte;int status;bool end;
 assert(!rx.take(&byte,1,&status,&end) && !status && !end);
 send_ok=true;open_ok=false;assert(!open_ble_subscription("{}"));
}
''')

    def test_ble_loop_does_not_open_wifi_or_retry_posts(self):
        src = (ROOT / 'components/muse/muse_chat_session.cpp').read_text()
        loop = src.split('static void hatch_task(void *arg)',1)[1].split('/* ---- Public API',1)[0]
        ble = loop.split('#if CONFIG_TRIGGR_BLE_RELAY',1)[1].split('#endif',1)[0]
        self.assertIn('poll_ble_subscription()', ble)
        self.assertIn('check_turn()', ble)
        self.assertIn('disconnect("BLE turn finished")', ble)
        self.assertNotIn('ensure_connected()', ble)
        self.assertNotIn('send_probe(', ble)
        app = (ROOT / 'main/app.c').read_text()
        standalone = app.split('static void __attribute__((noreturn)) run_ble_standalone(void)',1)[1].split('static void log_banner(',1)[0]
        self.assertIn('triggr_init();', standalone)
        self.assertIn('noise_ctrl_ble_start(', standalone)
