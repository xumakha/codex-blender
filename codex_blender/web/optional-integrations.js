export function initOptionalIntegrations({$,api,toast}) {
  let available=false;
  const message=$('gemini-status'), animationStatus=$('mixamo-status');
  function show(data) {
    $('gemini-service-enabled').checked=!!data.enabled;
    $('gemini-resolution').value=data.resolution;
    $('gemini-texture-mode').value=data.texture_mode;
    message.textContent=data.configured?'Đã lưu key Gemini. Nano Banana 3 sẵn sàng để kiểm tra kết nối.':'Chưa có key; Studio vẫn dùng luồng dựng thông thường.';
    $('gemini-delete-key').disabled=!data.saved;
  }
  async function load() {
    if(!available)return;
    try {show(await api('/api/gemini'));await animations();}
    catch(error){message.textContent=error.message;}
  }
  async function animations() {
    const data=await api('/api/animations/mixamo');
    animationStatus.textContent=data.message||`Đã có ${data.clips.length} clip trong thư viện.`;
    const rows=data.clips.map(clip=>{
      const row=document.createElement('li');
      row.textContent=`${clip.name} · ${Number(clip.length).toFixed(1)} giây · ${clip.human_motion?'Humanoid':'Cần sửa Avatar'}`;
      return row;
    });
    $('mixamo-clips').replaceChildren(...rows);
  }
  async function save(includeKey=false) {
    const body={enabled:$('gemini-service-enabled').checked,resolution:$('gemini-resolution').value,texture_mode:$('gemini-texture-mode').value};
    if(includeKey&&$('gemini-api-key').value.trim())body.api_key=$('gemini-api-key').value.trim();
    try {show(await api('/api/gemini',{method:'POST',body}));$('gemini-api-key').value='';toast('Đã lưu tùy chọn Gemini');}
    catch(error){message.textContent=error.message;toast(error.message,true);}
  }
  $('gemini-service-enabled').onchange=()=>save();
  $('gemini-save').onclick=()=>save(true);
  $('gemini-check').onclick=async()=>{
    const button=$('gemini-check');button.disabled=true;
    try {const data=await api('/api/gemini/check',{method:'POST',body:{}});message.textContent=data.reachable?'Kết nối Gemini thành công.':data.message;}
    catch(error){message.textContent=error.message;}finally{button.disabled=false;}
  };
  $('gemini-delete-key').onclick=async()=>{
    try {show(await api('/api/gemini',{method:'DELETE'}));$('gemini-api-key').value='';}
    catch(error){toast(error.message,true);}
  };
  $('mixamo-import').onclick=()=>$('mixamo-file').click();
  $('mixamo-refresh').onclick=()=>animations().catch(error=>toast(error.message,true));
  $('mixamo-file').onchange=async()=>{
    const input=$('mixamo-file'),file=input.files[0];if(!file)return;
    $('mixamo-import').disabled=true;
    try {
      const body=new FormData();body.append('file',file);body.append('name',$('mixamo-name').value.trim());
      const data=await api('/api/animations/mixamo',{method:'POST',body});animationStatus.textContent=data.message;
      setTimeout(()=>animations().catch(()=>{}),3000);
    }catch(error){animationStatus.textContent=error.message;toast(error.message,true);}
    finally{input.value='';$('mixamo-import').disabled=false;}
  };
  function enable(value){available=value;if(!value)message.textContent='Chạy lại start-studio.cmd sau khi tác vụ hoàn tất để bật tùy chọn mới.';}
  return {load,enable};
}
