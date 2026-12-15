"""FAL Studio for ChatGPT Desktop. One local interactive user per process."""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bridge import catalog, routing, specialists, core, cost_policy
from bridge.billing import BillingClient
from bridge.media import dimensions_from_header
from bridge.privacy import Vault

HOME = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'FalStudioChatGPT'
GROUPS = routing.factory_sets()
LABELS = {'off':'Выключено', 'economy':'Эконом', 'standard':'Средний',
          'pro':'Топ', 'custom':'Пользовательский'}
CHOICES = {k:v['display'] for k,v in catalog.MODEL_BY_ID.items()}
CHOICES.update({v:specialists.LABELS[k] for k,v in specialists.SPECIAL.items()})
tier, key, billing, limit = 'off', '', '', .10
pending = {}
root = None


def window():
    global root
    if root is None:
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        root.attributes('-topmost', True)
    return root


def confirm(text):
    from tkinter import messagebox
    return messagebox.askyesno('FAL Studio · ChatGPT Desktop', text, default='no', parent=window())


def configure():
    import tkinter as tk
    from tkinter import ttk
    global tier, limit, key, billing
    dlg = tk.Toplevel(window())
    dlg.title('FAL Studio · ChatGPT Desktop')
    dlg.attributes('-topmost', True)
    box = ttk.Frame(dlg, padding=14)
    box.pack(fill='both', expand=True)
    box.columnconfigure(0, weight=1)
    box.rowconfigure(5, weight=1)
    selected = tk.StringVar(value=tier)
    tabs = ttk.Frame(box)
    tabs.grid(row=0, sticky='w')
    for name,label in LABELS.items():
        ttk.Radiobutton(tabs, text=label, value=name, variable=selected).pack(side='left', padx=4)
    values = []
    for i,(label,initial) in enumerate([('Ключ FAL',key),('Ключ биллинга (необязательно)',billing),
                                        ('Порог с резервом, USD за запрос',str(limit))],1):
        field = ttk.Frame(box)
        field.grid(row=i, sticky='ew', pady=4)
        ttk.Label(field,text=label,width=35).pack(side='left')
        entry = ttk.Entry(field,show='*' if i<3 else '',width=32)
        entry.insert(0,initial)
        entry.pack(side='right',expand=True,fill='x')
        values.append(entry)
    ttk.Label(box,text='Модели пользовательского набора · множественный выбор').grid(row=4,sticky='w',pady=6)
    items=tk.Listbox(box,selectmode='multiple',exportselection=False,height=10)
    items.grid(row=5,sticky='nsew')
    scroll=ttk.Scrollbar(box,command=items.yview)
    scroll.grid(row=5,column=1,sticky='ns')
    items.configure(yscrollcommand=scroll.set)
    for i,(mid,label) in enumerate(CHOICES.items()):
        items.insert('end',label)
        if mid in GROUPS['custom']:
            items.selection_set(i)
    message=ttk.Label(box,text='Ключи остаются в памяти до отключения или завершения процесса.')
    message.grid(row=6,sticky='w',pady=7)
    def save():
        global tier, limit, key, billing
        chosen=[list(CHOICES)[i] for i in items.curselection()]
        new=selected.get()
        try:
            cap=float(values[2].get().replace(',','.'))
            if not .001<=cap<=10:
                raise ValueError()
        except ValueError:
            message.configure(text='Укажите порог от 0,001 до 10 USD.')
            return
        if new=='custom' and not chosen:
            message.configure(text='Выберите хотя бы одну модель.')
            return
        tier,limit=new,cap
        key,billing=([v.get().strip() for v in values[:2]] if tier!='off' else ('',''))
        GROUPS['custom']=chosen
        pending.clear()
        dlg.destroy()
    buttons=ttk.Frame(box)
    buttons.grid(row=7,sticky='e')
    ttk.Button(buttons,text='Отмена',command=dlg.destroy).pack(side='left')
    ttk.Button(buttons,text='Применить',command=save).pack(side='left',padx=6)
    dlg.protocol('WM_DELETE_WINDOW',dlg.destroy)
    dlg.wait_window()
    return inventory()


def inventory():
    return dict(tier=tier,enabled=tier!='off',configured=bool(key),billing_configured=bool(billing),
                limit_usd=limit,sets=GROUPS,models=[
                    dict(id=mid,name=label,active=mid in GROUPS.get(tier,[]),
                         max_references=row.get('max_reference_images',0),resolutions=row['resolutions'],
                         size_notice=routing.geometry_notice(row.get('edit_endpoint')))
                    for mid,label in CHOICES.items() if (row:=catalog.MODEL_BY_ID.get(mid))],
                specialists=[dict(id=v,name=CHOICES[v],operation=k,active=v in GROUPS.get(tier,[]))
                             for k,v in specialists.SPECIAL.items()])


def pick(count,mask=False):
    from tkinter import filedialog
    paths=filedialog.askopenfilenames(parent=window(),title='Выберите маску PNG' if mask else 'Выберите фото для FAL',
                                       filetypes=[('Изображения','*.png' if mask else '*.png *.jpg *.jpeg *.webp')])
    if len(paths)!=count:
        raise ValueError()
    items=[]
    total=0
    for name in paths:
        path=Path(name)
        if not path.is_file() or path.is_symlink() or str(path).startswith('\\\\'):
            raise ValueError()
        with path.open('rb') as f:
            data=f.read(10*1024*1024+1)
        total+=len(data)
        if len(data)>10*1024*1024 or total>20*1024*1024:
            raise ValueError()
        w,h=dimensions_from_header(data[:65536])
        mime='png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'jpeg' if data.startswith(b'\xff\xd8') else 'webp' if data[8:12]==b'WEBP' else ''
        if not mime or (mask and mime!='png') or w*h>24000000:
            raise ValueError()
        items.append('data:image/'+mime+';base64,'+base64.b64encode(data).decode())
    return items


def engine(ticket):
    client=core.Client(key)
    client.vault=Vault(key,HOME)
    # A separate scope per receipt prevents a grant being reused by another call or chat.
    return core.Engine(client,core.Journal(HOME),lambda notice:'decline',ticket)


def quote(args):
    mid=args['model_id']
    prompt=args['prompt']
    count=args.get('references',0)
    if mid not in GROUPS[tier]:
        return core.failure('outside_selected_set')
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>4000 or type(count)!=int or not 0<=count<=16:
        return core.failure('invalid_request')
    op=next((k for k,v in specialists.SPECIAL.items() if v==mid),None)
    if op and set(args)-{'model_id','prompt','references'}:
        return core.failure('specialist_uses_native_size_and_quality')
    if not confirm(f'Отправить в FAL текст и выбранные файлы для оценки без генерации?\n{CHOICES[mid]} · фото {count} · маска {"да" if op=="inpaint" else "нет"}\n\n{prompt}'):
        return core.failure('cancelled')
    images=pick(count) if count else []
    mask=pick(1,True)[0] if op=='inpaint' else None
    if sum(map(len,images))+len(mask or '')>28_000_000:
        return core.failure('references_too_large')
    ticket=secrets.token_hex(32)
    e=engine(ticket)
    if op:
        plan=specialists.prepare(op,prompt,images,{},limit,mask)
    else:
        settings=dict(catalog.DEFAULT_SETTINGS,model=mid,quality=args.get('quality','fast'),
                      aspect_ratio=args.get('aspect_ratio','square'),max_estimate_usd=limit)
        plan=e.prepare(prompt,settings=settings,images=images,requested_resolution=args.get('resolution'))
    if 'error_type' in plan:
        return plan
    payload=dict(plan['payload'])
    if op not in ('upscale','recraft'):
        payload['sync_mode']=False
    estimate=e.client.quote(payload,model=plan['model'],max_estimate_usd=10)
    amount=float(cost_policy.cost(estimate))
    info=dict(model=plan['model'],estimate_usd=estimate['estimated_usd'],planning_usd=amount,
              cap_usd=limit,inference_submitted=False,width=plan['width'],height=plan['height'],
              size_notice=routing.geometry_notice(plan['model']))
    if amount>limit:
        return core.failure('estimate_exceeds_local_limit',**info)
    pending.clear()
    pending[ticket]=(time.monotonic()+300,e,plan,images,mask,estimate)
    return dict(success=True,ticket=ticket,expires_seconds=300,**info)


def result(e,row):
    if row.get('success'):
        def read(ids):
            end=datetime.now(timezone.utc)
            return BillingClient(billing).read(ids,(end-timedelta(days=30)).isoformat(),end.isoformat()) if billing else {}
        cost_policy.price_summary(row,lambda ids:cost_policy.receipts(e.journal,e.session,ids,read))
    return {k:row[k] for k in ('success','error_type','job_id','model','width','height','requested_size',
            'size_matches_request','price_summary','billed_usd','local_files','inference_submitted') if k in row}


def execute(name,args):
    if name not in SPECS or not isinstance(args,dict) or set(args)-set(SPECS[name][1]) or not set(SPECS[name][2])<=set(args):
        return core.failure('invalid_arguments')
    if name=='fal_inventory':
        return inventory()
    if name=='fal_settings':
        return configure()
    if tier=='off' or not key:
        return core.failure('open_fal_settings')
    if name=='fal_rates':
        from bridge.discovery import Discovery
        from bridge.rate_card import card
        service=Discovery(HOME,lambda:key)
        ids=set(GROUPS[tier])
        for mid in GROUPS[tier]:
            endpoint=catalog.MODEL_BY_ID.get(mid,{}).get('edit_endpoint')
            if endpoint:
                ids.add(endpoint)
        rates,error=service.rates(sorted(ids),key,isolate_missing=True)
        return dict(success=bool(rates),rates=rates,examples=card(rates,key),
                    missing=sorted(ids-set(rates)),inference_submitted=False)
    if name=='fal_quote':
        return quote(args)
    ticket=args['ticket']
    if not isinstance(ticket,str) or not re.fullmatch('[a-f0-9]{64}',ticket):
        return core.failure('invalid_ticket')
    if name=='fal_generate' and ticket in pending:
        deadline,e,plan,images,mask,estimate=pending.pop(ticket)
        if time.monotonic()>deadline:
            return core.failure('expired')
        if not confirm(f"Разрешить одну платную отправку FAL?\n{plan['model']} · {LABELS[tier]}\nОценка {estimate['estimated_usd']} USD · с резервом {cost_policy.cost(estimate)} USD\nФактическое списание может отличаться. Фото {len(images)}.\n{plan['settings']['aspect_ratio']} · {plan['settings']['resolution']} · {plan['settings']['quality']}\n\n{plan['payload']['prompt']}"):
            return core.failure('cancelled')
        # Shared engine checks quote equality, revocation and durable reservation before POST.
        scope=e.journal.consent_state(ticket)
        plan['order_only']=True
        return result(e,e._submit(plan,ticket,images,mask,batch=(estimate,scope)))
    e=engine(ticket)
    with e.journal.connect() as db:
        match=db.execute("SELECT id FROM jobs WHERE json_extract(record,'$.session')=?",(ticket,)).fetchone()
    if not match:
        return core.failure('ticket_not_submitted_or_expired')
    if not confirm('Показать результат ранее отправленного запроса FAL в текущем чате?'):
        return core.failure('cancelled')
    return result(e,e.recover(match[0],wait_seconds=0))


TICKET={'ticket':{'type':'string','pattern':'^[a-f0-9]{64}$'}}
SPECS={
    'fal_inventory':('Local catalogue and active selection. No network.',{},[]),
    'fal_settings':('Open local user settings to enable or disable FAL, choose models and enter keys privately.',{},[]),
    'fal_rates':('Read active unit prices and square estimates. Uses no personal files or inference.',{},[]),
    'fal_quote':('Preview ONE image price. The user selects any reference files locally. Replaces prior preview.',
        {'model_id':{'type':'string','enum':list(CHOICES)},'prompt':{'type':'string','minLength':1,'maxLength':4000},
         'quality':{'type':'string','enum':['fast','balanced','high']},
         'references':{'type':'integer','minimum':0,'maximum':16},
         'resolution':{'type':'integer','minimum':512,'maximum':8192},
         'aspect_ratio':{'type':'string','enum':[r['value'] for r in catalog.ASPECT_RATIOS]}},['model_id','prompt']),
    'fal_generate':('One paid image operation after local confirmation. Use only a fresh approved quote.',TICKET,['ticket']),
    'fal_status':('Recover a receipt without generating again. Use the same ticket.',TICKET,['ticket'])}


def rpc(req):
    method=req.get('method')
    params=req.get('params',{})
    if method=='initialize':
        v=params.get('protocolVersion')
        return dict(protocolVersion=v if v in ('2024-11-05','2025-03-26','2025-06-18','2025-11-25') else '2025-11-25',
                    capabilities={'tools':{}},serverInfo={'name':'fal-studio','version':'0.1.0'})
    if method=='ping':
        return {}
    if method=='tools/list':
        return {'tools':[dict(name=n,description=d,inputSchema=dict(type='object',properties=p,required=r,additionalProperties=False),
                              annotations=dict(readOnlyHint=n=='fal_inventory',openWorldHint=n not in ('fal_inventory','fal_settings'),
                                               destructiveHint=n=='fal_generate'))
                         for n,(d,p,r) in SPECS.items()]}
    if method!='tools/call':
        raise LookupError()
    try:
        row=execute(params['name'],params.get('arguments',{}))
    except core.SafeError as exc:
        row=core.failure(str(exc))
    except Exception:
        row=core.failure('local_or_service_error_check_status_before_retry')
    content=[dict(type='text',text=json.dumps(row,ensure_ascii=False))]
    for file in row.get('local_files',[])[:1]:
        path=Path(file).resolve()
        if path.parent==(HOME/'private-media').resolve() and path.is_file() and path.stat().st_size<=3_000_000:
            content.append(dict(type='image',mimeType='image/'+{'.jpg':'jpeg','.png':'png','.webp':'webp'}[path.suffix],
                                data=base64.b64encode(path.read_bytes()).decode()))
    return dict(content=content,isError=row.get('success') is False)


if __name__=='__main__':
    for line in sys.stdin.buffer:
        response=dict(jsonrpc='2.0',id=None)
        try:
            request=json.loads(line)
            if 'id' not in request:
                continue
            response['id']=request['id']
            response['result']=rpc(request)
        except LookupError:
            response['error']=dict(code=-32601,message='Unknown method')
        except Exception:
            response['error']=dict(code=-32603,message='Request failed. Check ticket status before retrying.')
        print(json.dumps(response,ensure_ascii=True),flush=True)
