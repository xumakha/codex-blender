const project=new URLSearchParams(location.search).get('project');
const message=document.getElementById('message'), container=document.getElementById('reviews');
const base=`/api/projects/${encodeURIComponent(project)}/visual-reviews`;
const labels={pending:'Chờ duyệt',failed:'Cần sửa',approved:'Đã duyệt'};
async function load(){
  const response=await fetch(base);const rows=await response.json();
  if(!response.ok)throw new Error(rows.error||'Không tải được ảnh');
  container.replaceChildren();message.textContent=rows.length?'':'Dự án chưa có ảnh cần duyệt.';
  for(const row of rows){
    const article=document.createElement('article'),title=document.createElement('h2');
    title.textContent=`${labels[row.status]||row.status} · ${row.reviewer==='human'?'Người dùng':'AI'}`;
    const detail=document.createElement('p');detail.textContent=[...(row.review?.issues||[]),...(row.review?.warnings||[]),row.error||''].filter(Boolean).join('\n');
    const frames=document.createElement('div');frames.className='frames';
    for(let i=0;i<row.image_count;i++){
      const image=document.createElement('img');image.src=`${base}/image?record=${encodeURIComponent(row.record)}&index=${i}`;image.alt=`Ảnh thực tế ${i+1}`;image.loading='lazy';frames.append(image);
    }
    const note=document.createElement('textarea');note.placeholder='Nhận xét cụ thể: bộ phận, thời điểm và lỗi cần sửa';
    article.append(title,detail,frames,note);
    if(row.status==='approved'){note.remove();container.append(article);continue;}
    for(const [approve,label] of [[true,'Duyệt các ảnh này'],[false,'Yêu cầu sửa']]){
      const button=document.createElement('button');button.textContent=label;
      button.onclick=async()=>{button.disabled=true;try{
        const result=await fetch(base,{method:'POST',headers:{'Content-Type':'application/json','X-Studio-Request':'1'},body:JSON.stringify({record:row.record,approve,note:note.value})});
        const value=await result.json();if(!result.ok)throw new Error(value.error||'Không lưu được');await load();
      }catch(error){message.textContent=error.message;button.disabled=false;}};
      article.append(button);
    }
    container.append(article);
  }
}
load().catch(error=>{message.textContent=error.message;});
