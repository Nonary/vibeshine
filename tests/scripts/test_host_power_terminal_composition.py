#!/usr/bin/env python3
"""Exercise sleep admission with terminal recovery and cached encoder discovery.

TLS authority, sockets, native sleep and physical recovery are controlled endpoints.
No native power, stream, display or device operation is performed.
"""
import argparse
from pathlib import Path
import subprocess
p=argparse.ArgumentParser();p.add_argument('--source',type=Path,required=True);p.add_argument('--build-dir',type=Path,required=True);p.add_argument('--compiler',default='g++');p.add_argument('--json-include',default='');p.add_argument('--boost-include',default='');a=p.parse_args();root=a.source.resolve();out=a.build_dir.resolve();out.mkdir(parents=True,exist_ok=True)
nv=(root/'src/nvhttp.cpp').read_text()
def body(signature, indent='  '):
 s = nv.index(signature)
 end = '\n' + indent + '}'
 return nv[s:nv.index(end, s) + len(end)]
def statement(signature):
 s=nv.index(signature);return nv[s:nv.index('\n    };',s)+len('\n    };')]
terminal=body('  void terminate_all_streams_from_host(');post=body('  void post_sleep(')
capabilities=body('  struct http_encoder_capabilities_t ')+';\n'+body(
    '    http_encoder_capabilities_t advertised_encoder_capabilities_for_http(', '    ')

def windows_start_probe(handler):
 start = nv.index('#ifdef _WIN32\n      bool encoder_probe_failed = false;', nv.index(f'  void {handler}('))
 start = nv.index('\n', start) + 1
 probe = nv[start:nv.index('#else', start)]
 return (
    f'bool {handler}_encoder_probe_failed() {{\n'
    ' const struct { bool virtual_display; } session {false};\n'
    ' const auto *launch_session = &session;\n'
    + probe + ' return encoder_probe_failed;\n}\n'
 )

start_probes=windows_start_probe('launch')+windows_start_probe('resume')
adapter=statement('    auto run_on_blocking_pool =')+'\n'+statement('    auto run_blocking_nvhttp =')
route=statement('    https_server.resource["^/power-actions/v1/sleep$"]')
support=r'''
#include "src/host_stream_control.h"
#include "src/nvhttp_dispatch.h"
#include "src/power_action_http.h"
#include <atomic>
#include <chrono>
#include <future>
#include <functional>
#include <iostream>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <vector>
using namespace std::chrono_literals;
#define BOOST_LOG(level) std::cerr
std::function<void()> flush_endpoint,native_endpoint,physical_endpoint;
std::atomic<int> native_calls{0},physical_calls{0};
struct Response {
 bool close_connection_after_response=false;int status=0;std::string body;
 void write(const std::string&value){body=value;if(value.find("503")!=std::string::npos)status=503;}
 void write(SimpleWeb::StatusCode code,const std::string&value,const SimpleWeb::CaseInsensitiveMultimap&){status=static_cast<int>(code);body=value;}
 template<class Callback>void send(Callback complete){if(flush_endpoint)flush_endpoint();complete(SimpleWeb::error_code{});}
};
struct Request {std::string method="POST",content;std::multimap<std::string,std::string>header;std::string token;auto parse_query_string()const{return std::multimap<std::string,std::string>{{"token",token}};}};
using resp_https_t=std::shared_ptr<Response>;using req_https_t=std::shared_ptr<Request>;
using Handler=std::function<void(resp_https_t,req_https_t)>;
namespace thread_pool_util {struct ThreadPool{std::vector<std::function<void()>>tasks;template<class T>void push(T t){tasks.emplace_back(std::move(t));}void run(){auto ready=std::move(tasks);tasks.clear();for(auto&t:ready)t();}};}
struct Server {std::map<std::string,std::map<std::string,Handler>>resource;};
namespace rtsp_stream {void terminate_sessions(bool){}}
namespace webrtc_stream {void shutdown_all_sessions(){}}
namespace remote_session {void notify_monitor_shutdown(){}}
namespace proc {struct Proc{void terminate(){}}proc;}
namespace stream::session {struct cleanup_reservation_t{~cleanup_reservation_t(){}};bool finalize_shared_runtime_if_idle(const char*){return true;}bool has_shared_runtime_owner(){return false;}}
namespace remote_display_topology {struct Topology{bool shutdown_complete(){return true;}};Topology&instance(){static Topology t;return t;}}
namespace platf::virtual_display_cleanup {struct Result{bool virtual_displays_removed=true,physical_display_recovered=true;};Result terminate_all(const char*){++physical_calls;if(physical_endpoint)physical_endpoint();return {};}}
struct LUID {};
namespace config {
 struct video_t {
  enum class virtual_display_mode_e { disabled };
  virtual_display_mode_e virtual_display_mode = virtual_display_mode_e::disabled;
  std::string adapter_name, adapter_pnp_id;
 } video;
}
namespace platf {
 struct adapter_resolution_t {
  std::optional<LUID> luid;
  explicit operator bool() const { return luid.has_value(); }
 };
 adapter_resolution_t resolve_preferred_render_adapter(const std::string &, const std::string &) { return {}; }
}
namespace util {
 template<class F> struct guard_t {
  F callback;
  ~guard_t() { callback(); }
 };
 template<class F> guard_t<F> fail_guard(F callback) { return {callback}; }
}
namespace VDISPLAY {
 int ensure_calls = 0;
 struct ensure_display_result {
  bool owns_temporary_probe_request() const { return false; }
  bool ready_for_capture() const { return false; }
 };
 ensure_display_result ensure_display(const std::optional<LUID> & = std::nullopt) { ++ensure_calls; return {}; }
 void cleanup_ensure_display(const ensure_display_result &) {}
 namespace policy { bool should_ensure_probe_display(bool virtual_display) { return !virtual_display; } }
}
namespace video {
 using encoder_probe_adapter_hint_lease_t = unsigned;
 encoder_probe_adapter_hint_lease_t set_pending_virtual_display_adapter_hint(LUID) { return 1; }
 bool clear_pending_virtual_display_adapter_hint(encoder_probe_adapter_hint_lease_t) { return true; }
 struct advertised_encoder_capabilities_t {
  int hevc_mode, av1_mode, pyrowave_mode;
 };
 advertised_encoder_capabilities_t cached_caps {3, 2, 0};
 bool has_successful_encoder_probe() { return true; }
 int ordinary_probe_calls = 0;
 int probe_encoders() { ++ordinary_probe_calls; return 0; }
 std::function<void()> pyrowave_probe_endpoint;
 advertised_encoder_capabilities_t advertised_encoder_capabilities(bool, bool *complete, std::string *identity) {
  *complete = true;
  *identity = "luid=0:1";
  return cached_caps;
 }
 void retry_pending_pyrowave_probe() {
  pyrowave_probe_endpoint();
  cached_caps.pyrowave_mode = 2;
 }
 thread_pool_util::ThreadPool pyrowave_probe_pool;
 void schedule_pending_pyrowave_probe(std::string_view adapter_identity) {
  if (adapter_identity == "luid=0:1") {
   pyrowave_probe_pool.push(retry_pending_pyrowave_probe);
  }
 }
}
namespace nvhttp {
 std::mutex launch_request_mutex,stream_lifecycle_gate;
 std::mutex &stream_lifecycle_mutex(){return stream_lifecycle_gate;}
 bool has_stream_session_activity() { return false; }
 bool has_active_or_stopping_stream_session() { return false; }
 void log_http_encoder_capabilities(const video::advertised_encoder_capabilities_t &, bool,
                                    std::string_view, std::string_view) {}
 power_action::service_t paired_power_actions{stream_lifecycle_gate};
 power_action::hooks_t power_action_hooks(resp_https_t response,req_https_t){return{
  .authority=[] {return power_action::authority_t{"paired-client",true};},
  .supported=[] {return true;},.activity=[] {return power_action::activity_t{};},
  .suspend_if_authorized=[] {++native_calls;if(native_endpoint)native_endpoint();return true;},
  .respond=[response](const auto&value){return power_action::write_response(response,value);}
 };}
'''
common=r'''
}
int failures=0;void check(bool ok,const char*label){std::cout<<(ok?"PASS ":"FAIL ")<<label<<'\n';if(!ok)++failures;}
struct Gate {std::promise<void>arrived,release;std::shared_future<void>go=release.get_future();std::future<void>entered=arrived.get_future();void block(){arrived.set_value();go.wait();}bool wait(){return entered.wait_for(2s)==std::future_status::ready;}void open(){release.set_value();}};
bool odd(){auto limit=std::chrono::steady_clock::now()+2s;while(std::chrono::steady_clock::now()<limit){if(host_stream_control::request_ticket()&1)return true;std::this_thread::yield();}return false;}
bool counted(){std::lock_guard lock{host_stream_control::state().mutex};return host_stream_control::state().active>0;}
req_https_t request(){auto q=std::make_shared<Request>();auto hooks=nvhttp::power_action_hooks(std::make_shared<Response>(),q);q->token=nvhttp::paired_power_actions.capabilities(hooks).token;return q;}
struct Routes {thread_pool_util::ThreadPool pool;Server https_server;
 Routes(){auto &blocking_route_pool=pool;namespace dispatch=nvhttp::dispatch;auto mutation_admission=std::make_shared<single_flight::admission_t>();using nvhttp::post_sleep;
#define _WIN32
'''
checks=r'''
#undef _WIN32
 }
 void submit(resp_https_t r,req_https_t q){https_server.resource.at("^/power-actions/v1/sleep$").at("POST")(r,q);}
 void run(){pool.run();}
};
void queued(){
 Routes routes;auto before=std::make_shared<Response>();routes.submit(before,request());
 nvhttp::terminate_all_streams_from_host([]{return true;});routes.run();
 check(before->status==503&&native_calls==0,"actual registered sleep POST rejects pre-terminal queued acceptance");
 auto during=std::make_shared<Response>();auto q=request();host_stream_control::terminate([]{return true;},[&]{routes.submit(during,q);});routes.run();
 check(during->status==503&&native_calls==0,"actual registered sleep POST rejects intake queued during terminal after reopen");
 auto fresh=std::make_shared<Response>();routes.submit(fresh,request());routes.run();
 check(fresh->status==202&&native_calls==1,"actual power service permits legitimate fresh post-terminal acceptance");
}
void admitted(bool flush){
 Routes routes;Gate entered;auto q=request();auto response=std::make_shared<Response>();
 if(flush)flush_endpoint=[&]{entered.block();};else native_endpoint=[&]{entered.block();};
 routes.submit(response,q);auto worker=std::async(std::launch::async,[&]{routes.run();});
 check(entered.wait(),flush?"actual power response flush pauses with service lifecycle held":"actual power native endpoint pauses after accepted response");
 auto terminal=std::async(std::launch::async,[]{nvhttp::terminate_all_streams_from_host([]{return true;});});
 check(odd(),"terminal closes admission while registered power callback is admitted");
 check(counted()&&physical_calls==0&&terminal.wait_for(50ms)==std::future_status::timeout,"power callback remains counted across acceptance and native completion tail");
 entered.open();worker.get();terminal.get();
 check(response->status==202&&native_calls==1&&physical_calls==1,"terminal recovery follows admitted power service lifecycle release");
}
void late(){
 Routes routes;auto q=request();Gate physical;physical_endpoint=[&]{physical.block();};
 auto terminal=std::async(std::launch::async,[]{nvhttp::terminate_all_streams_from_host([]{return true;});});
 check(physical.wait(),"actual terminal is paused in physical recovery after lifecycle release");
 auto response=std::make_shared<Response>();routes.submit(response,q);routes.run();
 check(response->status==503&&native_calls==0,"actual sleep route cannot accept power action during terminal physical recovery");
 physical.open();terminal.get();
}
void cached_stream_starts_skip_pyrowave_retry() {
 int child_calls = 0;
 video::pyrowave_probe_endpoint = [&] { ++child_calls; };
 check(!nvhttp::launch_encoder_probe_failed(), "cached launch passes encoder admission");
 check(child_calls == 0, "cached launch does not call the due PyroWave retry");
 check(!nvhttp::resume_encoder_probe_failed(), "cached resume passes encoder admission");
 check(child_calls == 0, "cached resume does not call the due PyroWave retry");
 check(video::ordinary_probe_calls == 0 && VDISPLAY::ensure_calls == 0 &&
        video::pyrowave_probe_pool.tasks.empty() && video::cached_caps.pyrowave_mode == 0,
       "cached starts keep the ordinary cache and leave PyroWave work to discovery");
}
void sleep_during_pyrowave_retry() {
 namespace power = nvhttp::power_action;
 const power::service_t::clock::time_point now {};
 auto response = std::make_shared<Response>();
 auto hooks = nvhttp::power_action_hooks(response, std::make_shared<Request>());
 const auto available = nvhttp::paired_power_actions.capabilities(hooks, now);
 check(available.available, "idle paired client gets a sleep token before the retry");

 video::pyrowave_probe_endpoint = [] {};
 const auto first = nvhttp::advertised_encoder_capabilities_for_http();
 check(first.probe_complete && first.advertised.hevc_mode == 3 && first.advertised.av1_mode == 2 &&
        first.advertised.pyrowave_mode == 0 && VDISPLAY::ensure_calls == 0,
       "cached discovery returns ordinary capabilities before the PyroWave retry");
 if (video::pyrowave_probe_pool.tasks.empty()) {
  check(false, "cached discovery schedules the retry on a separate worker");
  return;
 }

 Gate retry;
 video::pyrowave_probe_endpoint = [&] { retry.block(); };
 auto worker = std::async(std::launch::async, [] { video::pyrowave_probe_pool.run(); });
 if (retry.wait()) {
  const auto pending = nvhttp::advertised_encoder_capabilities_for_http();
  check(pending.probe_complete && pending.advertised.hevc_mode == 3 && pending.advertised.av1_mode == 2 &&
         pending.advertised.pyrowave_mode == 0 && VDISPLAY::ensure_calls == 0,
        "another discovery returns the cached codecs while the retry is still running");
  const auto result = nvhttp::paired_power_actions.sleep({"POST", available.token, true}, hooks, now);
  check(result == power::result_e::requested && response->status == 202 && native_calls == 1,
        "idle sleep is accepted while the cached PyroWave retry is still running");
 } else {
  check(false, "the background worker entered the PyroWave retry");
 }
 retry.open();
 worker.get();
 const auto caps = nvhttp::advertised_encoder_capabilities_for_http();
 check(caps.probe_complete && caps.advertised.hevc_mode == 3 && caps.advertised.av1_mode == 2 &&
        caps.advertised.pyrowave_mode == 2 && VDISPLAY::ensure_calls == 0,
       "later discovery advertises the completed PyroWave result with the ordinary codecs");
}
int main(int argc, char **argv) {
 if (argc != 2) return 2;
 const std::string name = argv[1];
 if (name == "queued") queued();
 else if (name == "flush") admitted(true);
 else if (name == "native") admitted(false);
 else if (name == "late") late();
 else if (name == "pyrowave-retry") sleep_during_pyrowave_retry();
 else if (name == "cached-stream-starts") cached_stream_starts_skip_pyrowave_retry();
 else return 2;
 return failures ? 1 : 0;
}
'''
cpp=out/'production-power-terminal-composition.cpp';cpp.write_text(support+capabilities+'\n'+start_probes+terminal+'\n'+post+common+adapter+'\n'+route+checks)
exe=out/'production-power-terminal-composition';cmd=[a.compiler,'-std=c++23','-Wall','-Wextra','-Werror','-pthread','-I',str(root),'-I',str(root/'third-party')]
for include in (a.json_include+';'+a.boost_include).split(';'):
 if include:cmd+=['-I',str(Path(include).resolve())]
power_object=out/'power_action.o'
# The existing service uses defaulted aggregate members. Compile its complete
# body with normal warning flags; keep the extracted new fixture under Werror.
subprocess.run([arg for arg in cmd if arg!='-Werror']+['-c',str(root/'src/power_action.cpp'),'-o',str(power_object)],check=True)
subprocess.run(cmd+[str(cpp),str(power_object),'-lcrypto','-o',str(exe)],check=True)
failed=[]
for case in ['queued','flush','native','late','pyrowave-retry','cached-stream-starts']:
 print('CASE',case,flush=True)
 try:
  result=subprocess.run([str(exe),case],timeout=12)
  if result.returncode:failed.append(case)
 except subprocess.TimeoutExpired:failed.append(case+': timeout')
if failed:raise SystemExit('Failed cases: '+', '.join(failed))
