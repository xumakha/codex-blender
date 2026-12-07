const definitions=[['inventory','Kiểm tra prompt và thư viện','lượt'],['assets','Chuẩn bị assets','mục'],['screenplay','Lập kịch bản','cảnh'],['scenes','Dựng khung cảnh','cảnh'],['unity_quality','AI kiểm tra hình ảnh','cảnh'],['audio','Chuẩn bị âm thanh','phần'],['render','Render video','khung hình'],['encode','Ghép và xuất video','file']];
export function pipelineProgress(project){
  const saved=project.progress||{}, job=project.job;
  const workflow=['planning','preparing_audio','exporting'].includes(project.state)||project.state==='paused'||project.automatic_visual_review?.status==='waiting';
  const useJob=job&&!workflow;
  const current=useJob?(['encoding','completed'].includes(job.state)||job.frames_total&&job.frames_rendered>=job.frames_total?'encode':'render'):project.progress_stage;
  const stages=definitions.map(([id,label,unit])=>{
    let value=saved[id];
    if(useJob&&id==='render')value={completed:job.frames_rendered||0,total:job.frames_total||1,state:['encoding','completed'].includes(job.state)?'completed':'running'};
    if(useJob&&id==='encode')value={completed:job.state==='completed'?1:0,total:1,state:current==='encode'?'running':'pending'};
    if(useJob&&job.state==='completed'&&id==='encode')value.state='completed';
    if(!value)return {id,label,unit,state:useJob&&!['render','encode'].includes(id)?'skipped':'pending',completed:0,total:0,percent:0};
    const completed=Math.max(0,Number(value.completed)||0),total=Math.max(1,Number(value.total)||1);
    return {...value,id,label,unit,completed,total,percent:Math.min(100,Math.floor(completed/total*100))};
  });
  return {stages,active:stages.find(s=>s.id===current)};
}

export function renderPipeline(project,esc){
  return pipelineProgress(project).stages.map(s=>`<div class="pipeline-step ${s.state}"><div class="pipeline-label"><span>${esc(s.label)}</span><span>${s.state==='pending'?'Chờ xử lý':s.state==='skipped'?'Không cần chạy':`${s.percent}% · ${s.completed}/${s.total} ${s.unit}`}</span></div><div class="progress-track" role="progressbar" aria-label="${esc(s.label)}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${s.percent}"><div style="width:${s.percent}%"></div></div>${s.id===project.progress_stage&&s.state==='running'&&s.detail?`<small>${esc(s.detail)}</small>`:''}</div>`).join('');
}
