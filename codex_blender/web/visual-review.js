const project=new URLSearchParams(location.search).get('project');
const message=document.getElementById('message'), container=document.getElementById('reviews');
const projectURL=`/api/projects/${encodeURIComponent(project)}`,base=`${projectURL}/visual-reviews`;
const labels={pending:'AI chưa hoàn tất kiểm tra',failed:'AI phát hiện vấn đề cần sửa',approved:'Đã kiểm tra'};
let lastRows;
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
    message.textContent='AI chưa hoàn tất kiểm tra hình ảnh. Ảnh và tiến trình đã được giữ lại. '+(automatic.error||'');
  }else if(['planning','preparing_audio'].includes(state.state)){
    message.textContent=state.planning_detail||'AI đang chuẩn bị và kiểm tra hình ảnh tự động.';
  }else if(state.state==='error'){
    message.textContent=state.error||'Quy trình chưa hoàn tất. Ảnh và checkpoint đã được giữ lại.';
  }else if(quality?.checked&&!quality.failed_shots?.length){
    const next={rendering:'Video đang render.',completed:'Video đã hoàn tất.',failed:'Render chưa hoàn tất.'};
    message.textContent=`Đã kiểm tra ${quality.checked} cảnh. ${next[state.job?.state]||'Các bước tiếp theo được thực hiện tự động.'}`;
  }else{
    message.textContent=state.planning_detail||(rows.length?'AI tự kiểm tra và sửa các cảnh chưa đạt.':'Dự án chưa có preview để AI kiểm tra.');
  }
  const signature=JSON.stringify(rows);
  if(signature===lastRows)return;
  lastRows=signature;
  container.replaceChildren();
  for(const row of rows){
    const article=document.createElement('article'),title=document.createElement('h2');
    const number=Number.isInteger(row.shot_index)?`Cảnh ${row.shot_index+1} · `:'';
    title.textContent=`${number}${row.label||'Hình ảnh preview'} · ${labels[row.status]||row.status}`;
    const detail=document.createElement('p');
    detail.textContent=[...(row.review?.issues||[]),...(row.review?.warnings||[]),row.error||'',
      row.reviewer==='human'?'Quyết định người dùng đã lưu từ trước.':''].filter(Boolean).join('\n');
    const frames=document.createElement('div');frames.className='frames';
    for(let i=0;i<row.image_count;i++){
      const image=document.createElement('img');image.src=`${base}/image?record=${encodeURIComponent(row.record)}&index=${i}`;image.alt=`Ảnh thực tế ${i+1}`;image.loading='lazy';frames.append(image);
    }
    article.append(title,detail,frames);
    container.append(article);
  }
}
async function refresh(){
  try{await load();}catch(error){message.textContent=error.message;}
  setTimeout(refresh,3000);
}
refresh();
