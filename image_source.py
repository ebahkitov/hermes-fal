"""Per-conversation image policy. Never submits a request from a hook."""
import re,sqlite3
from contextlib import closing
from .settings import canonical_session

def image_request(text):
    if not isinstance(text,str):return False
    s=text.casefold()[:5000]
    if re.search(r'не (генерируй|создавай|рисуй)|без генерации|напиши промпт|проверь|проанализируй|как (создать|сгенерировать)|do not generate',s):return False
    if re.fullmatch(r'\s*(?:а\s+)?(?:теперь|повтори|сделай|давай)(?:\s+то же самое)?\s+(?:с помощью|через|с)\s+(?:fal(?:\.ai)?|фал)[.!?\s]*',s):
        return True
    if re.search(r'(?m)^\s*карточка товара\s*[:—-]\s*(?:заголовок|подзаголовок|стиль|фон|дизайн|референс)',s):return True
    if re.search(r'\b(?:поменяй|замени|переставь|измени|обработай|отретушируй|отредактируй|перекрась|убери|удали|увеличь|вырежи|раздели|edit|retouch|swap|replace|remove|upscale)\b.{0,100}\b(?:лиц[аоеу]?|фон(?:а|ом|е|ы|у)?|фото\w*|изображ\w*|картин\w*|сним\w*|сло[ия]|faces?|background|photos?|images?)\b',s,re.S):
        return True
    return bool(re.search(r'нарисуй|проиллюстрируй|(?:сказк|журнал|книг).{0,70}иллюстрац|сгенерируй.{0,90}(карт|изобр|фото|макет|облож|баннер|постер|иллюстрац|логотип)|(?:сделай|создай|подготовь|оформи).{0,70}(фотосес|карточк.{0,35}(товар|озон|ozon)|картинк|изображени|фото|обложк|постер|баннер|иллюстрац|логотип)|(?:generate|create|draw|render).{0,60}(image|photo|picture|poster|illustration|product card)',s,re.S))

def image_intent(text,history):
    if not isinstance(text,str):
        return None
    if re.fullmatch(r'(?i)\s*(?:повтори(?: запрос| ещё раз| еще раз)?|сделай ещё раз|repeat(?: the request)?|try again)[.!?\s]*',text):
        for row in reversed((history or [])[-60:]):
            if not isinstance(row,dict) or row.get('role')!='user':
                continue
            prior=row.get('content')
            if isinstance(prior,list):
                prior=' '.join(part.get('text','') for part in prior if isinstance(part,dict) and isinstance(part.get('text'),str))
            if not isinstance(prior,str):
                return None
            if re.fullmatch(r'(?i)\s*(?:повтори(?: запрос)?|repeat)[.!?\s]*',prior):
                continue
            text=prior
            break
    if not image_request(text):
        return None
    if re.search(r'(?i)поменяй лица местами|обменяй лица|swap faces',text) and not re.search(
            r'(?i)только одн|одну фот|коллаж|only one|one image',text):
        return 'pair'
    return 'image'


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
    if mode=='chat':
        return {'context':'Use only chat_image_generate for this image request with the current conversation provider. Include user attachments as reference_images. If unavailable, explain and stop. Never use FAL, another provider or a retry.'}
    if mode=='pair':
        return {'context':'Use fal_safe_generate ONCE with paired_edit=true and the two original reference_images in the original order. Write one symmetric instruction to apply the second face to the first photo while preserving background, lighting and pose. The tool automatically reverses the order for the second output. No model_id, no clarify, no extra calls. Display both separate results and price_summary. If incomplete, report how many succeeded and stop.'}
    if mode=='video':
        return {'context':'For this explicit short video request use fal_safe_generate with media=video and prompt only. Wan 580p 16:9, 81 frames. Clarify incompatible requests. No retries. Return the video URL.'}
    tool='chat_image_generate' if mode=='chat' else 'fal_safe_generate'
    planning = ('For a series with one user-provided character image, pass character_reference and plan for one input. For quality review call fal_safe_photo review with ordered jobs, then vision_analyze. For ordinary edits call fal_safe_generate directly with attachments. Automatic matching and price checks are included. '
                'Omit model_id unless explicitly named. Never retry on cancellation. '
                'Respect named models. Never substitute a named model or retry. For specialist operations use capabilities instead. '
                'For publication or requested quality review use vision_analyze if available on the returned images. '
                'Report any defects, ask before paid corrections. Never claim unperformed review. ') if mode=='fal' else ''
    return {'context':planning+f'For illustrated publications, stories, articles or picture books, use FAL when selected, write title and narrative copy per image in pages and deliver one composed PDF by default. For print books when FAL is enabled use one fal_safe_generate with book (title, characters, style, back, activity), set book.budget_usd for an explicit spending limit on that book, common prompt, series_prompts and matching pages. Each series_prompts entry goes to ONE independent image call. Start each with visual subject and fixed appearance, then specific action, setting, composition. For FLUX Schnell write concise English visual descriptions in prompt and series_prompts, never mention counts, chapters, budget, page layout or approval in visual prompts. Keep pages and book copy in user language. Return block, cover, ZIP and revision. Keep prose separate from artwork prompts. For existing jobs use fal_safe_photo without regeneration. Image creation request. Use only {tool} for the image. If deferred, use tool_search and tool_describe for {tool}, then tool_call with one entry per call for the appropriate tool. For standalone artwork only, include requested typography verbatim in the image prompt. Pass user-supplied reference attachments when applicable. Never use Python, SVG, HTML, shell, delegation or another model to create or typeset this image. If unavailable, explain and stop. No automatic retries.'}

def choose(lookup, count, preferred):
    """Only the current conversation provider. No registry enumeration."""
    if not isinstance(preferred,str) or not preferred.strip() or 'fal' in preferred.casefold():
        return None
    try:
        provider=lookup(preferred)
        if not provider or provider.name!=preferred or not provider.is_available():
            return None
        caps=provider.capabilities()
        if ('image' if count else 'text') not in caps.get('modalities',[]):
            return None
        if count and (caps.get('source_image_role')=='style' or count>caps.get('max_reference_images',0)):
            return None
        return provider
    except Exception:
        return None

def native(args,lookup,*,preferred=None):
    prompt=args.get('prompt')
    refs=args.get('reference_images',[])
    ratio=args.get('aspect_ratio','square')
    if not isinstance(prompt,str) or not prompt.strip() or ratio not in ('square','portrait','landscape') or not isinstance(refs,list) or len(refs)>16 or any(not isinstance(i,str) or not i.strip() for i in refs):
        return {'success':False,'error':'invalid_image_input'}
    provider=choose(lookup,len(refs),preferred)
    if provider is None:return {'success':False,'error':'chat_image_unavailable','inference_submitted':False}
    return provider.generate(prompt=prompt,aspect_ratio=ratio,reference_image_urls=refs or None)
