const project=new URLSearchParams(location.search).get('project');
const message=document.getElementById('message'), container=document.getElementById('reviews');
const projectURL=`/api/projects/${encodeURIComponent(project)}`,base=`${projectURL}/visual-reviews`;
const labels={pending:'AI chưa hoàn tất kiểm tra',failed:'AI phát hiện vấn đề cần sửa',approved:'Đã kiểm tra'};
let lastRows;
async function post(url,body){
  const response=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-Studio-Request':'1'},body:JSON.stringify(body)});
  const result=await response.json();
  if(!response.ok)throw new Error(result.error||'Chưa thực hiện được thao tác');
  return result;
}
async function load(){
  const [response,projectResponse]=await Promise.all([fetch(`${base}?current=1`),fetch(projectURL)]);
  const [rows,state]=await Promise.all([response.json(),projectResponse.json()]);
  if(!response.ok||!projectResponse.ok)throw new Error(rows.error||state.error||'Không tải được kết quả');
  const automatic=state.automatic_visual_review,quality=state.unity_quality;
  if(state.state==='paused'||state.pause_requested){
    message.textContent='Quy trình đã tạm dừng theo yêu cầu. Ảnh và checkpoint vẫn được giữ lại.';
  }else if(state.state==='error'&&automatic?.status==='waiting'){
    message.textContent='AI đang tự kiểm tra hình ảnh và sẽ tự tiếp tục quy trình. Bạn không cần thao tác duyệt ảnh.';
  }else if(state.state==='error'&&automatic?.status==='unavailable'){
    message.textContent=(automatic.kind==='unity_quality'
      ?'Các lượt tự sửa chưa giải quyết được lỗi cảnh. Ảnh và tiến trình đã được giữ lại. '
      :'AI chưa hoàn tất kiểm tra hình ảnh. Ảnh và tiến trình đã được giữ lại. ')+(automatic.error||'');
  }else if(['planning','preparing_audio'].includes(state.state)){
    message.textContent=state.planning_detail||'AI đang chuẩn bị và kiểm tra hình ảnh tự động.';
  }else if(state.state==='error'){
    message.textContent=rows.some(row=>row.reviewer==='human'&&row.status==='approved')&&!rows.some(row=>row.status==='failed')
      ?'Đã lưu duyệt cảnh. Hệ thống tự tiếp tục từ checkpoint.'
      :state.error||'Quy trình chưa hoàn tất. Ảnh và checkpoint đã được giữ lại.';
  }else if(quality?.checked&&!quality.failed_shots?.length){
    const next={rendering:'Video đang render.',completed:'Video đã hoàn tất.',failed:'Render chưa hoàn tất.'};
    message.textContent=`Đã kiểm tra ${quality.checked} cảnh. ${next[state.job?.state]||'Các bước tiếp theo được thực hiện tự động.'}`;
  }else{
    message.textContent=state.planning_detail||(rows.length?'AI tự kiểm tra và sửa các cảnh chưa đạt.':'Dự án chưa có preview để AI kiểm tra.');
  }
  document.getElementById('resume').disabled=['planning','preparing_audio','exporting'].includes(state.state);
  const signature=JSON.stringify([rows,state.state,state.pause_requested]);
  if(signature===lastRows)return;
  lastRows=signature;
  container.replaceChildren();
  for(const row of rows){
    const article=document.createElement('article'),title=document.createElement('h2');
    const number=Number.isInteger(row.shot_index)?`Cảnh ${row.shot_index+1} · `:'';
    title.textContent=`${number}${row.label||'Hình ảnh preview'} · ${labels[row.status]||row.status}`;
    const detail=document.createElement('p');
    detail.textContent=[...(row.review?.issues||[]),...(row.review?.warnings||[]),row.error||'',
      row.reviewer==='human'?'Đã lưu quyết định duyệt của bạn.':''].filter(Boolean).join('\n');
    const frames=document.createElement('div');frames.className='frames';
    for(let i=0;i<row.image_count;i++){
      const image=document.createElement('img');image.src=`${base}/image?record=${encodeURIComponent(row.record)}&index=${i}`;image.alt=`Ảnh thực tế ${i+1}`;image.loading='lazy';frames.append(image);
    }
    article.append(title,detail,frames);
    if(row.image_count){
      const note=document.createElement('textarea');note.placeholder='Ghi chú hoặc mô tả lỗi cần sửa';note.setAttribute('aria-label','Nhận xét cảnh');
      const approve=document.createElement('button'),reject=document.createElement('button');
      approve.textContent='Duyệt cảnh này';reject.textContent='Yêu cầu sửa cảnh';
      const running=['planning','preparing_audio','exporting'].includes(state.state);
      approve.disabled=reject.disabled=running;
      async function decide(accept){
        if(!accept&&!note.value.trim()){message.textContent='Hãy mô tả lỗi cần sửa trong ô nhận xét.';note.focus();return;}
        approve.disabled=reject.disabled=true;
        try{
          await post(base,{record:row.record,approve:accept,note:note.value});
          lastRows=undefined;await load();
          message.textContent=state.state==='paused'||state.pause_requested?'Đã lưu nhận xét. Tiến trình vẫn tạm dừng theo yêu cầu.'
            :accept?'Đã lưu duyệt cảnh. Hệ thống tự tiếp tục từ checkpoint.':'Đã lưu lỗi cần sửa. Hệ thống tự tiếp tục sửa từ checkpoint.';
        }catch(error){message.textContent=error.message;approve.disabled=reject.disabled=false;}
      }
      approve.addEventListener('click',()=>decide(true));reject.addEventListener('click',()=>decide(false));
      article.append(note,approve,reject);
    }
    container.append(article);
  }
}
document.getElementById('resume').addEventListener('click',async()=>{
  const button=document.getElementById('resume');button.disabled=true;
  try{await post(`/api/processes/${encodeURIComponent(project)}/resume`,{});lastRows=undefined;await load();}
  catch(error){message.textContent=error.message;}
  finally{button.disabled=false;}
});
async function refresh(){
  try{await load();}catch(error){message.textContent=error.message;}
  setTimeout(refresh,3000);
}
refresh();
