"""Verify real browser preview gain with isolated APIs and a local sine-wave fixture."""
import io
import json
import math
from pathlib import Path
import struct
import sys
from urllib.parse import parse_qs, urlparse
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from playwright.sync_api import sync_playwright
from codex_blender.studio import Draft


def main():
    stream=io.BytesIO()
    with wave.open(stream,'wb') as audio:
        audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(48000)
        audio.writeframes(b''.join(struct.pack('<h',round(3276*math.sin(2*math.pi*440*i/48000))) for i in range(96000)))
    fixture=stream.getvalue()
    assets=[{'path':name,'name':name,'kind':'audio','tags':[],'bytes':len(fixture),'source':'imported'}
            for name in ('music.wav','voice.wav','another.wav')]
    draft=Draft(title='Preview volume QA',voice_mode='upload',voice_file='voice.wav',
                music='music.wav',voice_volume=.4,music_volume=.2).model_dump(mode='json')
    project={'id':'a'*32,'draft':draft,'state':'idle','jobs':[],'scene_current':False}
    preferences={'video':{},'ui':{}}
    errors=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe',
                                  headless=True,args=['--disable-gpu'])
        page=browser.new_page(viewport={'width':1440,'height':1000})
        page.on('pageerror',lambda error:errors.append(str(error)))
        page.on('dialog',lambda dialog:dialog.accept())
        page.add_init_script('''window.qaSources={};
            const NativeAudioContext=window.AudioContext;
            window.AudioContext=class extends NativeAudioContext{
                createMediaElementSource(audio){
                    const source=super.createMediaElementSource(audio),connect=source.connect.bind(source);
                    source.connect=(target,...args)=>{window.qaSources[audio.id]={source,gain:target,context:this};return connect(target,...args)};
                    return source;
                }
            };''')
        def route_request(route):
            request=route.request;path=urlparse(request.url).path
            if path=='/api/preferences':
                if request.method=='POST':
                    for section,value in request.post_data_json.items():preferences[section].update(value)
                route.fulfill(json=preferences)
            elif path=='/api/credentials/elevenlabs':route.fulfill(json={'configured':False})
            elif path=='/api/bootstrap':route.fulfill(json={'assets':assets,'projects':[{'id':project['id'],'title':draft['title']}],
                'settings':{'assets_directory':'QA'},'voices':[{'id':draft['voice_id'],'name':'QA voice','language':'vi','gender':'Nam'}],
                'blender_ready':True,'codex_available':True})
            elif path=='/api/library':route.fulfill(json={'assets':assets,'settings':{'assets_directory':'QA'}})
            elif path=='/api/projects':route.fulfill(json=[{'id':project['id'],'title':draft['title']}])
            elif path=='/api/projects/'+project['id']:
                if request.method=='PUT':project['draft']=request.post_data_json
                route.fulfill(json=project)
            elif path=='/api/voice-preview':route.fulfill(json={'path':'voice.wav'})
            elif path=='/api/assets/file':
                assert parse_qs(urlparse(request.url).query)['path'][0] in ('music.wav','voice.wav','another.wav')
                route.fulfill(body=fixture,content_type='audio/wav')
            elif not path.startswith('/api/'):
                file=ROOT/'codex_blender/web'/(path.lstrip('/') or 'index.html')
                if file.is_file():route.fulfill(body=file.read_bytes(),content_type={'.html':'text/html','.js':'text/javascript','.css':'text/css'}.get(file.suffix,'application/octet-stream'))
                else:route.fulfill(status=404,body='')
            else:route.fulfill(status=404,json={'error':'Unexpected QA endpoint: '+path})
        page.route('**/*',route_request)
        page.goto('http://127.0.0.1:8769/',wait_until='networkidle')
        page.locator('[data-tab="audio"]').click()
        assert page.locator('#music-player').evaluate('node=>node.volume')==.2
        assert page.locator('#uploaded-voice-player').evaluate('node=>node.volume')==.4
        page.locator('#music-player').evaluate('async node=>{node.loop=true;await node.play()}')
        page.locator('#music-volume').fill('.37')
        assert page.locator('#music-player').evaluate('node=>node.volume')==.37
        assert page.locator('#music-volume-value').inner_text()=='37%'
        page.locator('#music').select_option('another.wav')
        assert page.locator('#music-player').evaluate('node=>node.volume')==.37
        page.locator('#music-player').evaluate('node=>node.volume=.6')
        page.wait_for_function('document.querySelector("#music-volume").value==="0.6"')
        assert page.locator('#music-volume-value').inner_text()=='60%'
        page.locator('#music-volume').fill('.37')
        player=page.locator('#uploaded-voice-player')
        player.evaluate('async node=>{node.loop=true;await node.play()}')
        page.locator('#voice-volume').fill('1.5')
        page.wait_for_function('window.qaSources["uploaded-voice-player"]?.context.state==="running"')
        page.evaluate('''()=>{const entry=qaSources['uploaded-voice-player'];entry.analyser=entry.context.createAnalyser();entry.analyser.fftSize=2048;entry.gain.connect(entry.analyser)}''')
        def rms(level):
            page.locator('#voice-volume').fill(str(level))
            page.wait_for_timeout(150)
            return page.evaluate('''()=>{const entry=qaSources['uploaded-voice-player'],data=new Float32Array(entry.analyser.fftSize);entry.analyser.getFloatTimeDomainData(data);return Math.sqrt(data.reduce((sum,v)=>sum+v*v,0)/data.length)}''')
        baseline=rms(1)
        measured={str(level):rms(level) for level in (0,.4,1.5,2)}
        assert baseline>.01,baseline
        for level,value in measured.items():
            assert abs(value/baseline-float(level))<.035,(level,value,baseline)
        player.evaluate('node=>node.volume=.3')
        page.wait_for_function('document.querySelector("#voice-volume").value==="0.3"')
        assert page.locator('#voice-volume-value').inner_text()=='30%'
        assert page.evaluate('qaSources["uploaded-voice-player"].gain.gain.value')==1
        page.locator('#voice-volume').fill('1.5')
        page.locator('[data-voice="tts"]').click()
        assert player.evaluate('node=>node.paused')
        page.locator('#preview-voice').click()
        page.wait_for_function('!document.querySelector("#tts-player").paused')
        assert page.locator('#tts-player').evaluate('node=>node.volume')==1
        assert page.evaluate('qaSources["tts-player"].gain.gain.value')==1.5
        page.locator('#voice-volume').fill('.25')
        assert page.locator('#tts-player').evaluate('node=>node.volume')==.25
        assert page.evaluate('qaSources["tts-player"].gain.gain.value')==1
        page.locator('#preview-voice').click()
        page.wait_for_function('!document.querySelector("#tts-player").paused')
        assert page.locator('#tts-player').evaluate('node=>node.volume')==.25
        assert len(page.evaluate('Object.keys(qaSources)'))==2
        page.wait_for_timeout(400)
        page.reload(wait_until='networkidle')
        assert page.locator('#voice-volume').input_value()=='0.25'
        assert page.locator('#tts-player').evaluate('node=>node.volume')==.25
        assert page.locator('#music-player').evaluate('node=>node.volume')==.37
        page.locator('[data-tab="audio"]').click()
        page.locator('#voice-volume').fill('1.5')
        page.wait_for_timeout(400)
        page.reload(wait_until='networkidle')
        page.locator('[data-tab="audio"]').click()
        page.locator('#preview-voice').click()
        page.wait_for_function('!document.querySelector("#tts-player").paused&&qaSources["tts-player"].context.state==="running"')
        assert page.evaluate('qaSources["tts-player"].gain.gain.value')==1.5
        assert not errors,errors
        report={'passed':True,'music_live_volume':True,'voice_live_volume':True,'voice_boost_rms_ratios':
                {key:round(value/baseline,3) for key,value in measured.items()},'native_volume_sync':True,
                'tts_volume':True,'source_changes':True,'reload_preferences':True,'page_errors':errors}
        output=ROOT/'outputs/preview-volume-qa';output.mkdir(exist_ok=True)
        (output/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False))
        browser.close()


if __name__=='__main__':main()
