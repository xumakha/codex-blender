export function initCodexAccount({$,api,toast}) {
  const button=$('codex-switch-account'), cancel=$('codex-cancel-login');
  const refresh=$('codex-refresh-account'), link=$('codex-login-link');
  const status=$('codex-account-status'), detail=$('codex-login-status');
  let timer, pending=false, busy=false, lastState, available=true, enabled=false;
  const usage=$('codex-usage'), note=$('codex-usage-status');
  let supportsUsage=false, generation=0, usageTimer, owner=null;
  function meter(id, windowData) {
    const row=$(id), bar=row.querySelector('progress'), used=windowData?.used_percent;
    row.hidden=!Number.isFinite(used);
    if(row.hidden)return;
    row.dataset.level=used>=100?'full':used>=80?'high':'normal';
    row.querySelector('span').textContent=used+'% đã dùng';
    bar.value=used;bar.hidden=false;
    const reset=windowData.resets_at;
    row.querySelector('small').textContent=reset?'Đặt lại lúc '+new Date(reset*1000).toLocaleString('vi-VN',
      {hour:'2-digit',minute:'2-digit',day:'2-digit',month:'2-digit'}):'Chưa có thời điểm đặt lại';
  }
  async function updateUsage(data,active) {
    clearTimeout(usageTimer);
    const current=++generation;
    usage.hidden=!supportsUsage||active||!data.authenticated||data.method!=='chatgpt';
    if(usage.hidden){owner=null;return;}
    if(owner!==data.email || owner===null){
      meter('codex-five-hour');meter('codex-weekly');
      note.textContent='Đang đọc hạn mức Codex…';
    }
    owner=data.email;
    if($('page-settings').hidden || document.hidden)return;
    usage.setAttribute('aria-busy','true');
    let limits;
    try {limits=await api('/api/codex/usage',{method:'POST',body:{}});}
    catch {limits={};}
    if(current!==generation)return;
    meter('codex-five-hour',limits.five_hour);
    meter('codex-weekly',limits.weekly);
    note.textContent=!limits.five_hour&&!limits.weekly?'Chưa đọc được hạn mức Codex. Bấm Kiểm tra lại để thử lại.':
      !limits.five_hour?'Codex chưa cung cấp hạn mức 5 giờ.':!limits.weekly?'Codex chưa cung cấp hạn mức tuần.':'';
    usage.setAttribute('aria-busy','false');
    usageTimer=setTimeout(()=>{if(!$('page-settings').hidden&&!document.hidden)load(true);},60000);
  }
  function controls() {
    button.disabled=!enabled||!available||pending||busy||['starting','waiting'].includes(lastState);
    cancel.disabled=refresh.disabled=!enabled||pending||busy;
  }
  function render(data) {
    const login=data.login||{}, active=['starting','waiting'].includes(login.state);
    status.textContent=data.status_error||(!data.available?'Chưa tìm thấy Codex CLI trên máy.':active?'Đang đổi tài khoản…':
      data.authenticated?`Đã đăng nhập${data.email?` · ${data.email}`:data.method==='api_key'?' bằng API key':' bằng ChatGPT'}`:'Chưa đăng nhập Codex.');
    available=data.available;
    updateUsage(data,active);
    button.textContent=data.authenticated?'Đổi tài khoản Codex':'Đăng nhập Codex';
    cancel.hidden=!active;
    link.hidden=!(active&&login.url);
    if(!link.hidden)link.href=login.url;else link.removeAttribute('href');
    const messages={starting:'Đang mở trang đăng nhập OpenAI…',waiting:'Chọn tài khoản bạn muốn dùng trên trang OpenAI. Đăng nhập xong, Studio sẽ tự cập nhật.',
      completed:'Đăng nhập thành công. Bạn có thể quay lại tác vụ và bấm Tiếp tục.',
      cancelled:'Đã hủy đăng nhập. Bấm Đăng nhập Codex nếu cần kết nối lại.',expired:'Phiên đăng nhập đã hết thời gian chờ. Bấm Đăng nhập Codex để thử lại.'};
    detail.textContent=login.error||messages[login.state]||'';
    detail.hidden=!detail.textContent;detail.classList.toggle('login-error',login.state==='failed');
    status.setAttribute('aria-busy',String(active));
    if(login.state==='completed'&&lastState&&lastState!=='completed')toast('Đã đăng nhập tài khoản Codex');
    lastState=login.state;
    controls();
    clearTimeout(timer);
    if(active)timer=setTimeout(()=>load(),1800);
  }
  async function load(force=false) {
    if(!enabled||pending||busy)return;
    pending=true;controls();
    try {render(await api('/api/codex/account'+(force?'?refresh=1':'')));}
    catch(error) {
      ++generation;owner=null;usage.hidden=true;
      detail.hidden=false;detail.textContent=error.message;
      // Keep tracking an open login if the server briefly disconnects.
      if(['starting','waiting'].includes(lastState))timer=setTimeout(()=>load(),3000);
    } finally {pending=false;controls();}
  }
  async function change(method) {
    if(!enabled||busy||pending)return;
    busy=true;controls();clearTimeout(timer);
    try {render(await api('/api/codex/account',{method,body:{}}));}
    catch(error) {detail.hidden=false;detail.textContent=error.message;toast(error.message,true);}
    finally {busy=false;controls();await load(true);}
  }
  button.onclick=()=>change('POST');
  cancel.onclick=()=>change('DELETE');
  refresh.onclick=()=>load(true);
  window.addEventListener('focus',()=>load());
  function enable(value,withUsage=false) {
    supportsUsage=withUsage;
    enabled=value;controls();
    if(!enabled)status.textContent='Khi tác vụ đang chạy hoàn tất, chạy lại start-studio.cmd rồi tải lại trang để bật đăng nhập Codex trên web.';
  }
  controls();
  return {load,enable};
}
