export function createAudioPreview({$,onError}){
  let context;
  const entries=[['music-player','music-volume'],['uploaded-voice-player','voice-volume'],['tts-player','voice-volume']]
    .map(([player,control])=>({audio:$(player),control:$(control),expected:1,gain:null,source:null}));

  function boost(entry){
    if(entry.gain)return;
    const AudioContext=window.AudioContext||window.webkitAudioContext;
    if(!AudioContext)throw new Error('Trình duyệt chưa hỗ trợ nghe thử voice trên 100%.');
    context ||= new AudioContext();
    const gain=context.createGain(),source=context.createMediaElementSource(entry.audio);
    source.connect(gain).connect(context.destination);
    entry.gain=gain;entry.source=source;
  }
  function apply(entry){
    const level=Math.max(0,Number(entry.control.value)||0);
    if(level>1)boost(entry);
    entry.expected=Math.min(1,level);
    if(entry.gain)entry.gain.gain.value=Math.max(1,level);
    if(Math.abs(entry.audio.volume-entry.expected)>1e-6)entry.audio.volume=entry.expected;
  }
  function update(){
    try{for(const entry of entries)apply(entry);}
    catch(error){onError(error.message);}
  }
  function resume(){
    update();
    if(context?.state==='suspended')context.resume().catch(error=>onError(error.message));
  }
  for(const entry of entries){
    entry.audio.addEventListener('play',resume);
    entry.audio.addEventListener('volumechange',()=>{
      if(Math.abs(entry.audio.volume-entry.expected)<1e-6)return;
      if(entry.control.disabled){apply(entry);return;}
      entry.control.value=String(entry.audio.volume);
      entry.control.dispatchEvent(new Event('input',{bubbles:true}));
    });
  }
  for(const control of new Set(entries.map(entry=>entry.control)))control.addEventListener('input',resume);
  return {update,resume};
}
