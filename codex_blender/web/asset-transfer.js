export function initAssetTransfer({$,api,safe,loadLibrary}) {
  const exporting=$('library-export'), importing=$('library-import');
  const input=$('library-import-input'), status=$('library-transfer-status');
  async function transfer(message, action) {
    exporting.disabled=importing.disabled=true;
    status.hidden=false;status.textContent=message;status.setAttribute('aria-busy','true');
    try {await action();}
    catch(error) {status.textContent=error.message;throw error;}
    finally {exporting.disabled=importing.disabled=false;status.removeAttribute('aria-busy');}
  }
  exporting.onclick=safe(()=>transfer('Đang đóng gói thư viện assets…',async()=>{
    const result=await api('/api/library/export',{method:'POST',body:{}});
    const link=document.createElement('a');
    link.href=result.download_url;link.download='studio-assets.zip';
    document.body.append(link);link.click();link.remove();
    status.textContent='Đã tạo gói assets. Nhập file ZIP này trên máy khác để đồng bộ thư viện.';
  }));
  importing.onclick=()=>{input.value='';input.click();};
  input.onchange=safe(async()=>{
    const file=input.files[0];if(!file)return;
    try {
      await transfer('Đang nhập và kiểm tra gói assets…',async()=>{
        if(file.size>2*1024**3)throw new Error('Gói assets tối đa 2 GB');
        const form=new FormData();form.append('file',file);
        const result=await api('/api/library/import',{method:'POST',body:form});
        await loadLibrary();
        status.textContent=`Đã nhập ${result.imported} file; bỏ qua ${result.skipped} file đã có.`+
          (result.conflicts_preserved?' Các phiên bản khác nội dung được giữ riêng.':'');
      });
    } finally {input.value='';}
  });
}
