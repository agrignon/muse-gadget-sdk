"""Exercise the production session ACK handler with actual cJSON on the host."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class TypedAckTest(unittest.TestCase):
    def test_only_identified_typed_receipts_reach_console(self):
        source = (ROOT / 'components/muse/muse_chat_session.cpp').read_text()
        start = source.index('static void on_chat_ack(stream_t *s)')
        end = source.index('/* ---- Turn: speech ---- */', start)
        handler = source[start:end]
        cjson = ROOT / 'managed_components/espressif__cjson/cJSON'
        self.assertTrue((cjson / 'cJSON.c').exists(), 'Run the firmware build first')
        harness = r'''
#include <cassert>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include "cJSON.h"
struct stream_t {char line[512]; size_t len;};
static struct {char user_ids[2][96]; bool text, acked;} s_turn;
static int receipts, events, marks;
static bool s_option_sending;
static struct option_t {int generation;} option_send, option_save;
static option_t *s_option_send = &option_send, *s_option_save = &option_save;
static int64_t s_option_state_us;
#define MUSE_OPTIONS_UNCERTAIN 1
#define MUSE_OPTIONS_SELECTED 2
#define K_OPTION_STATE 3
static void muse_options_result(int, int, bool, const char *) {assert(false);}
static uint32_t esp_random() {return 1;}
static cJSON *muse_options_state_body(option_t *, const char *) {assert(false); return nullptr;}
static bool open_stream(int, const char *, const char *, const char *, const char *, const char *, bool) {assert(false); return false;}
static int64_t now_us() {return 0;}
#define M_ACK 1
#define MUSE_HATCH_EV_SENT 1
#define ESP_LOGI(...) ((void)0)
static void mark(int) {marks++;}
static void emit(int, const char *) {events++;}
static void muse_hatch_console(const char *type, const char *text, const char *fields) {
    assert(!strcmp(type,"ack") && !text && !fields); receipts++;
}
static size_t copy_string(char *to, const char *from, size_t cap) {
    snprintf(to,cap,"%s",from); return strlen(from);
}
#define strlcpy copy_string
''' + handler + r'''
static void run(const char *json, bool typed, int expected) {
    memset(&s_turn,0,sizeof(s_turn)); s_turn.text=typed;
    receipts=events=marks=0;
    stream_t s={}; snprintf(s.line,sizeof(s.line),"%s",json); s.len=strlen(s.line);
    on_chat_ack(&s);
    assert(receipts==expected && events==1 && marks==1 && s_turn.acked);
}
int main() {
    run("{\"result\":{\"message_id\":\"user-1\"}}",true,1);
    run("{\"message_id\":\"user-2\"}",true,1);
    run("{\"result\":{\"message_id\":\"voice-1\"}}",false,0);
    run("{}",true,0);
    run("not json",true,0);
    run("{\"message_id\":\"\"}",true,0);
    run("{\"message_id\":42}",true,0);
    run("{\"reply_to_message_id\":\"parent-only\"}",true,0);
}
'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'test.cpp').write_text(harness)
            subprocess.run([os.environ.get('CC', 'cc'), '-I'+str(cjson), '-c',
                            str(cjson / 'cJSON.c'), '-o', str(path / 'cjson.o')], check=True)
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall',
                            '-Wextra', '-Werror', '-I'+str(cjson), str(path / 'test.cpp'),
                            str(path / 'cjson.o'), '-o', str(path / 'test')], check=True)
            subprocess.run([str(path / 'test')], check=True)

    def test_authoritative_final_text_includes_same_length_corrections(self):
        source = (ROOT / 'components/muse/muse_chat_session.cpp').read_text()
        start = source.index('static void message_done(int i, const char *final_text)')
        end = source.index('static void add_reply_text(', start)
        harness = r'''
#include <cassert>
#include <cstring>
#include <cstddef>
struct msg_t {bool done, inside_marker; size_t len, console_bytes, marker_prefix; int tts; char id[16];};
static struct {msg_t msgs[1]; bool text;} s_turn;
static int finals, dones;
static char final_seen[128];
#define M_DONE 1
#define TTS_NONE 0
#define TTS_QUEUED 1
#define ESP_LOGI(...) ((void)0)
static void mark(int) {}
static void append_text(msg_t &, const char *) {}
static const char widget_open[] = "<widget>";
static void append_visible(msg_t &, const char *, size_t) {}
static void muse_hatch_console(const char *type, const char *text, const char *, ...) {
    if (!strcmp(type,"final")) { finals++; strcpy(final_seen,text); }
    if (!strcmp(type,"message_done")) dones++;
}
''' + source[start:end] + r'''
int main() {
    s_turn.text=true; s_turn.msgs[0].console_bytes=strlen("TRIGGR_ACK old");
    message_done(0,"TRIGGR_ACK new");
    assert(finals==1 && dones==1 && !strcmp(final_seen,"TRIGGR_ACK new"));
    message_done(0,"duplicate");assert(finals==1 && dones==1);
    s_turn.msgs[0].done=false;message_done(0,nullptr);
    assert(finals==1 && dones==2);
    s_turn.msgs[0].done=false;message_done(0,"a longer final reply");
    assert(finals==2 && dones==3 && !strcmp(final_seen,"a longer final reply"));
    s_turn.msgs[0].done=false;message_done(0,"");
    assert(finals==3 && dones==4 && !final_seen[0]);
}
'''
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            (path / 'test.cpp').write_text(harness)
            subprocess.run([os.environ.get('CXX', 'c++'), '-std=c++17', '-Wall',
                            '-Wextra', '-Werror', str(path / 'test.cpp'),
                            '-o', str(path / 'test')], check=True)
            subprocess.run([str(path / 'test')], check=True)
