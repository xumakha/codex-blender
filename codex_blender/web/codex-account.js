export function initCodexAccount({$,api,toast}) {
  const button=$('codex-switch-account'), cancel=$('codex-cancel-login');
  const refresh=$('codex-refresh-account'), link=$('codex-login-link');
  const status=$('codex-account-status'), detail=$('codex-login-status');
  let timer, pending=false, busy=false, lastState, available=true, enabled=false;
  function controls() {
    button.disabled=!enabled||!available||pending||busy||['starting','waiting'].includes(lastState);
    cancel.disabled=refresh.disabled=!enabled||pending||busy;
  }
  function render(data) {
    const login=data.login||{}, active=['starting','waiting'].includes(login.state);
    status.textContent=data.status_error||(!data.available?'Chưa tìm thấy Codex CLI trên máy.':active?'Đang đổi tài khoản…':
      data.authenticated?`Đã đăng nhập${data.email?` · ${data.email}`:data.method==='api_key'?' bằng API key':' bằng ChatGPT'}`:'Chưa đăng nhập Codex.');
    available=data.available;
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
  function enable(value) {
    enabled=value;controls();
    if(!enabled)status.textContent='Khi tác vụ đang chạy hoàn tất, chạy lại start-studio.cmd rồi tải lại trang để bật đăng nhập Codex trên web.';
  }
  controls();
  return {load,enable};
}
