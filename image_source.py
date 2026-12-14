"""Per-conversation image policy. Never submits a request from a hook."""
import re,sqlite3
from contextlib import closing
from .settings import canonical_session

def image_request(text):
    if not isinstance(text,str):return False
    s=text.casefold()[:5000]
    if re.search(r'не (генерируй|создавай|рисуй)|без генерации|напиши промпт|проверь|проанализируй|как (создать|сгенерировать)|do not generate',s):return False
    if re.search(r'(?m)^\s*карточка товара\s*[:—-]\s*(?:заголовок|подзаголовок|стиль|фон|дизайн|референс)',s):return True
    return bool(re.search(r'нарисуй|проиллюстрируй|(?:сказк|журнал|книг).{0,70}иллюстрац|сгенерируй.{0,90}(карт|изобр|фото|макет|облож|баннер|постер|иллюстрац|логотип)|(?:сделай|создай|подготовь|оформи).{0,70}(фотосес|карточк.{0,35}(товар|озон|ozon)|картинк|изображени|фото|обложк|постер|баннер|иллюстрац|логотип)|(?:generate|create|draw|render).{0,60}(image|photo|picture|poster|illustration|product card)',s,re.S))

def source(directory,session,value=None):
    sid=canonical_session(session)
    if value is not None and value not in ('chat','fal'):raise ValueError('invalid_image_source')
    directory.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(directory/'image-source.sqlite3',timeout=2)) as db,db:
        db.execute('create table if not exists sources(session text primary key, mode text not null)')
        if value is not None:
            db.execute('insert or replace into sources values(?,?)',(sid,value))
        row=db.execute('select mode from sources where session=?',(sid,)).fetchone()
        if row and row[0] not in ('chat','fal'):raise ValueError('invalid_image_source')
        return row[0] if row else 'chat'

def guide(mode):
    if mode=='video':
        return {'context':'For this explicit short video request use fal_safe_generate with media=video and prompt only. Wan 580p 16:9, 81 frames. Clarify incompatible requests. No retries. Return the video URL.'}
    tool='chat_image_generate' if mode=='chat' else 'fal_safe_generate'
    planning = ('For a series with one user-provided character image, pass character_reference and plan for one input. For quality review call fal_safe_photo review with ordered jobs, then vision_analyze. Before editing, use fal_safe_photo operation plan with input count per output and mask/markup requirements. '
                'Prefer the saved model when compatible. If incompatible, explain the proposed compatible model and pass model_id for this call only. '
                'Respect named models. Never substitute a named model or retry. For specialist operations use capabilities instead. '
                'For publication or requested quality review use vision_analyze if available on the returned images. '
                'Report any defects, ask before paid corrections. Never claim unperformed review. ') if mode=='fal' else ''
    return {'context':planning+f'For illustrated publications, stories, articles or picture books, use FAL when selected, write title and narrative copy per image in pages and deliver one composed PDF by default. Keep prose separate from artwork prompts. For existing jobs use fal_safe_photo without regeneration. Image creation request. Use only {tool} for the image. If deferred, use tool_search and tool_describe for {tool}, then tool_call with one entry per call for the appropriate tool. For standalone artwork only, include requested typography verbatim in the image prompt. Pass user-supplied reference attachments when applicable. Never use Python, SVG, HTML, shell, delegation or another model to create or typeset this image. If unavailable, explain and stop. No automatic retries.'}

def choose(lookup,providers,count=0,preferred=None):
    """Choose before submitting. Never retry through another provider."""
    seen=set()
    def candidates():
        for name in ('openai-codex',preferred):
            if name:
                try:yield name,lookup(name)
                except Exception:continue
        for item in providers():
            yield getattr(item,'name',''),item
    for name,p in candidates():
        if not p or not isinstance(name,str) or not name or name in seen:continue
        seen.add(name)
        actual=getattr(p,'name',name)
        if not isinstance(actual,str) or any('fal' in s.casefold() for s in (name,actual)):continue
        try:
            if not p.is_available():continue
            caps=p.capabilities()
            if ('image' if count else 'text') not in caps.get('modalities',[]):continue
            if count and (caps.get('source_image_role')=='style' or count>caps.get('max_reference_images',0)):continue
            return p
        except Exception:continue
    return None

def native(args,lookup,providers=lambda:(),preferred=None):
    prompt=args.get('prompt')
    refs=args.get('reference_images',[])
    ratio=args.get('aspect_ratio','square')
    if not isinstance(prompt,str) or not prompt.strip() or ratio not in ('square','portrait','landscape') or not isinstance(refs,list) or len(refs)>16 or any(not isinstance(i,str) or not i.strip() for i in refs):
        return {'success':False,'error':'invalid_image_input'}
    provider=choose(lookup,providers,len(refs),preferred)
    if provider is None:return {'success':False,'error':'chat_image_unavailable','inference_submitted':False}
    return provider.generate(prompt=prompt,aspect_ratio=ratio,reference_image_urls=refs or None)
