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
CHOICES = {k:v['display'] for k,v in catalog.MODEL_BY_ID.items()}
CHOICES.update({v:specialists.LABELS[k] for k,v in specialists.SPECIAL.items()})
tier, key, billing, limit = 'off', '', '', .10
pending = {}
inputs = {}
root = None
rate_cache = {}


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


def secret_controls(entry, message):
    import tkinter as tk
    from tkinter import ttk

    def paste(event=None):
        try:
            value=entry.clipboard_get().strip()
        except tk.TclError:
            message.configure(text='Текст недоступен. Скопируйте ключ и повторите вставку.')
            return 'break'
        if not value or not value.isprintable() or any(c.isspace() for c in value):
            message.configure(text='Скопируйте один ключ без пробелов и переносов строк.')
            return 'break'
        entry.delete(0,'end')
        entry.insert(0,value)
        entry.focus_set()
        message.configure(text='Ключ вставлен. Выберите набор и нажмите «Применить».')
        return 'break'

    menu=tk.Menu(entry,tearoff=False)
    menu.add_command(label='Вставить',command=paste)
    menu.add_command(label='Очистить',command=lambda:entry.delete(0,'end'))
    def popup(event):
        entry.focus_set()
        menu.tk_popup(event.x_root,event.y_root)
        return 'break'

    entry.configure(exportselection=False)
    entry.bind('<Button-3>',popup)
    entry.bind('<<Paste>>',paste)
    entry.bind('<Shift-Insert>',paste)
    # The Windows virtual key is VK_V for both English V and Russian М.
    def shortcut(event):
        if event.keycode==0x56 or event.keysym.lower() in ('v','cyrillic_em'):
            return paste()
    entry.bind('<Control-KeyPress>',shortcut)
    ttk.Button(entry.master,text='Вставить',command=paste).pack(side='right',padx=(6,0))


def load_rates(members, credential):
    from bridge.discovery import Discovery
    from bridge.rate_card import card
    service=Discovery(HOME,lambda:credential)
    ids=set(members)
    ids.update(catalog.MODEL_BY_ID[m]['edit_endpoint'] for m in members
               if catalog.MODEL_BY_ID.get(m,{}).get('edit_endpoint'))
    isolated=specialists.SPECIAL['upscale']
    rates,error=service.rates(sorted(ids-{isolated}),credential,isolate_missing=True)
    if isolated in ids and error in (None,'catalog_http_404'):
        rates.update(service.rates([isolated],credential)[0])
    return dict(success=bool(rates),rates=rates,examples=card(rates,credential),
                missing=sorted(ids-set(rates)),inference_submitted=False)


def money(amount):
    if amount is None:
        return 'нет оценки'
    return '$'+format(amount,'.9f').rstrip('0').rstrip('.').replace('.',',')


def rate_text(data,mid):
    rates=data.get('rates',{}).get(mid,[])
    unit=' · '.join((money(r['unit_price']) if r['currency']=='USD' else
                     str(r['unit_price'])+' '+r['currency'])+' / '+r['unit'] for r in rates)
    cell=data.get('examples',{}).get(mid,{}).get('1',{})
    if cell.get('create') is not None:
        return '≈ '+money(cell['create'])+' · 1K'
    return unit or 'Нет тарифа'


SLOTS=tuple('custom'+str(i) for i in range(1,6))
MODES={'off':'Выключено','auto':'Авто','custom':'Мои наборы'}


def read_sets(db=None):
    if db is None and (HOME/'sets.sqlite3').exists():
        from contextlib import closing
        import sqlite3
        with closing(sqlite3.connect(HOME/'sets.sqlite3')) as con:
            return read_sets(con)
    values={k:('Набор '+k[-1],[]) for k in SLOTS}
    if db is not None:
        db.execute('CREATE TABLE IF NOT EXISTS selections (slot TEXT PRIMARY KEY, title TEXT, members TEXT)')
        for k,title,raw in db.execute('SELECT slot,title,members FROM selections'):
            if k in values:
                values[k]=(title,[x for x in json.loads(raw) if x in CHOICES])
    return values


def write_sets(before,after):
    from contextlib import closing
    import sqlite3
    if set(after)!=set(SLOTS):
        raise ValueError('invalid_slots')
    HOME.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(HOME/'sets.sqlite3')) as db,db:
        db.execute('BEGIN IMMEDIATE')
        actual=read_sets(db)
        for k in SLOTS:
            title,ids=after[k]
            if after[k]==before[k]:
                continue
            if actual[k]!=before[k]:
                raise ValueError('changed')
            if (not title or len(title)>32 or not title.isprintable() or
                    len(ids)!=len(set(ids)) or not set(ids)<=set(CHOICES)):
                raise ValueError('invalid_set')
            db.execute('INSERT OR REPLACE INTO selections VALUES (?,?,?)',(k,title,json.dumps(ids)))
        return read_sets(db)


GROUPS={'auto':list(CHOICES)}
LABELS={'off':'Выключено','auto':'Авто'}
def sync_sets(values):
    for k,(title,ids) in values.items():
        LABELS[k]=title
        GROUPS[k]=ids


sync_sets(read_sets() if __name__=='__main__' else {k:('Набор '+k[-1],[]) for k in SLOTS})


def protect(raw,decode=False):
    """Windows DPAPI, current user; never fall back to plaintext."""
    import ctypes as c
    from ctypes import wintypes as w
    if sys.platform!='win32':
        raise OSError('Windows required')
    class Blob(c.Structure):
        _fields_=[('size',w.DWORD),('data',c.c_void_p)]
    buf=c.create_string_buffer(raw)
    src=Blob(len(raw),c.addressof(buf))
    dst=Blob()
    dll=c.WinDLL('crypt32',use_last_error=True)
    call=dll.CryptUnprotectData if decode else dll.CryptProtectData
    call.argtypes=[c.POINTER(Blob),c.c_void_p,c.c_void_p,c.c_void_p,c.c_void_p,w.DWORD,c.POINTER(Blob)]
    call.restype=w.BOOL
    free=c.WinDLL('kernel32').LocalFree
    free.argtypes=[c.c_void_p]
    free.restype=c.c_void_p
    try:
        if not call(c.byref(src),None,None,None,None,1,c.byref(dst)):
            raise OSError('Windows encryption failed')
        return c.string_at(dst.data,dst.size)
    finally:
        c.memset(buf,0,len(raw))
        if dst.data:
            c.memset(dst.data,0,dst.size)
            free(dst.data)


def save_access(credentials,mode,cap):
    import tempfile
    HOME.mkdir(parents=True,exist_ok=True)
    if mode not in ('off',*GROUPS) or not .001<=cap<=10:
        raise ValueError('invalid_preferences')
    blob=protect(json.dumps([*credentials,mode,cap]).encode('utf8'))
    with tempfile.NamedTemporaryFile(dir=HOME,delete=False) as out:
        out.write(blob)
    os.replace(out.name,HOME/'access.bin')


def restore_access():
    path=HOME/'access.bin'
    if not path.exists():
        return '','','off',.10
    a,b,mode,cap=json.loads(protect(path.read_bytes(),True))
    if not all(isinstance(v,str) for v in (a,b)) or not .001<=cap<=10:
        raise ValueError('invalid_preferences')
    if mode not in GROUPS or not GROUPS[mode]:
        mode='off'
    return a,b,mode,cap


def load_access():
    global key,billing,tier,limit
    try:
        a,b,tier,limit=restore_access()
    except (ValueError,TypeError,OSError):
        key,billing,tier,limit='','','off',.10
        return False
    key,billing=(a,b) if tier!='off' else ('','')
    return True


def access_stamp():
    return tuple(p.stat().st_mtime_ns if p.exists() else None
                 for p in (HOME/'access.bin',HOME/'sets.sqlite3'))


def refresh_access():
    global last_stamp
    stamp=access_stamp()
    if stamp!=last_stamp:
        pending.clear()
        inputs.clear()
        rate_cache.clear()
        sync_sets(read_sets())
        load_access()
        last_stamp=stamp


last_stamp=None
if __name__=='__main__':
    refresh_access()


def configure():
    import queue
    import threading
    import tkinter as tk
    from tkinter import ttk
    try:
        saved_a,saved_b,_,_=restore_access()
    except (ValueError,TypeError,OSError):
        if not confirm('Windows не открыла сохранённые ключи. Заменить их при сохранении?'):
            return inventory()
        saved_a,saved_b='',''
    dlg=tk.Toplevel(window())
    dlg.title('FAL Studio · ChatGPT Desktop')
    dlg.attributes('-topmost',True)
    bg,white,ink,muted,blue='#F3F4F8','#FFFFFF','#191B21','#565C69','#0067D9'
    dlg.configure(bg=bg)
    scale=max(1.,dlg.winfo_fpixels('1i')/96)
    px=lambda n:round(n*scale)
    font=('Segoe UI',10)
    bold=('Segoe UI Semibold',10)
    style=ttk.Style(dlg)
    style.theme_use('clam')
    style.configure('TEntry',fieldbackground='#F7F8FA',bordercolor='#E8EAF0',lightcolor='#F7F8FA',darkcolor='#F7F8FA')
    style.map('TEntry',bordercolor=[('focus',blue)])
    style.configure('TButton',font=bold,foreground=blue,background='#EDF4FF',borderwidth=0,padding=(7,5))
    style.configure('Vertical.TScrollbar',arrowsize=11,background='#C8CDD7',troughcolor=white,borderwidth=0)
    style.layout('Fal.Treeview',[('Treeview.treearea',{'sticky':'nswe'})])
    style.configure('Fal.Treeview',font=font,rowheight=px(33),background=white,foreground=ink,fieldbackground=white,borderwidth=0)
    style.map('Fal.Treeview',background=[('selected','#DDEEFF')],foreground=[('selected','#003E89')])
    style.configure('Fal.Treeview.Heading',font=bold,background='#E9ECF2',foreground=muted,
                    relief='flat',borderwidth=0,padding=(8,5))
    dlg.columnconfigure(0,weight=1)
    dlg.rowconfigure(4,weight=1)
    def row(y,color=bg,pad=5,sticky='ew'):
        frame=tk.Frame(dlg,bg=color)
        frame.grid(row=y,column=0,padx=px(20),pady=px(pad),sticky=sticky)
        return frame
    def label(parent,text,face=font,color=ink,**kwargs):
        return tk.Label(parent,text=text,font=face,bg=parent['bg'],fg=color,**kwargs)
    def button(parent,text,fn,primary=False):
        color=blue if primary else white
        outline=tk.Canvas(parent,bg=parent['bg'],bd=0,highlightthickness=0,height=px(34),width=1)
        b=tk.Button(outline,text=text,command=fn,relief='flat',bd=0,font=bold,
                    padx=px(3),pady=0,cursor='hand2',bg=color,fg=white if primary else blue,
                    activebackground='#DDEEFF',activeforeground=ink,highlightthickness=0)
        outline.configure(width=b.winfo_reqwidth()+px(20))
        b.place(relx=.5,rely=.5,anchor='center',relwidth=1,width=-px(12))
        def draw(event=None):
            outline.delete('edge')
            w,h=outline.winfo_width(),outline.winfo_height()
            r=px(10)
            outline.create_polygon(r,0,w-r,0,w,0,w,r,w,h-r,w,h,w-r,h,r,h,0,h,0,h-r,0,r,0,0,
                                   smooth=True,fill=b['bg'],outline='',tags='edge')
        outline.bind('<Configure>',draw)
        outline.bind('<Button-1>',lambda e:b.invoke())
        b.repaint=draw
        return b
    head=row(0,pad=9)
    label(head,'FAL Studio',('Segoe UI Semibold',17)).pack(side='left')
    label(head,'Настройки изображений   ·   0.2.0',font,muted).pack(side='right')
    before=read_sets()
    slot=tier if tier in SLOTS else SLOTS[0]
    names={k:tk.StringVar(dlg,value=before[k][0]) for k in SLOTS}
    choices={k:list(before[k][1]) for k in SLOTS}
    selected=tk.StringVar(dlg,value='custom' if tier in SLOTS else tier)
    tabs=row(1,'#E3E5EB',0)
    data=dict(rate_cache.get('data',{})) if time.monotonic()-rate_cache.get('at',-600)<600 else {}
    loaded_at=rate_cache.get('at',0)
    busy=False
    messages=queue.SimpleQueue()
    status=row(5,pad=2)
    message=label(status,'',font,muted,anchor='w',justify='left',wraplength=px(625))
    message.pack(fill='x')
    def note(text,error=False):
        message.configure(text=text,fg='#B22B25' if error else muted)
    account=row(2,white,8)
    forget=tk.BooleanVar(dlg,value=False)
    fields=[]
    for i,(name,initial) in enumerate([('Ключ FAL'+(' · сохранён' if saved_a else ''),''),
                                     ('Ключ биллинга'+(' · сохранён' if saved_b else ' · по желанию'),''),
                                     ('Порог за запрос, USD',str(limit))]):
        field=tk.Frame(account,bg=white)
        field.pack(fill='x',padx=px(12),pady=px(5))
        label(field,name,font,ink,width=28,anchor='w').pack(side='left')
        entry=ttk.Entry(field,show='*' if i<2 else '',width=22,font=font)
        entry.insert(0,initial)
        if i<2:
            secret_controls(entry,message)
        entry.pack(side='right',expand=True,fill='x',ipady=px(3))
        fields.append(entry)
    access=tk.Frame(account,bg=white)
    access.pack(fill='x',padx=px(12),pady=(0,px(4)))
    label(access,'Windows шифрует ключи для вашей учётной записи.',('Segoe UI',9),muted).pack(side='left')
    if saved_a or saved_b:
        tk.Checkbutton(access,text='Удалить оба ключа',variable=forget,bg=white,fg=muted,
                       command=lambda:invalidate()).pack(side='right')
    def credentials():
        return tuple(v.get().strip() or ('' if forget.get() else prior)
                     for v,prior in zip(fields[:2],(saved_a,saved_b)))
    editor=tk.Frame(account,bg='#EAF1FD')
    slot_var=tk.StringVar(dlg,value=slot)
    label(editor,'Набор',bold).pack(side='left',padx=px(10))
    def change_slot():
        nonlocal slot
        slot=slot_var.get()
        title_entry.configure(textvariable=names[slot])
        search.set('')
    for k in SLOTS:
        tk.Radiobutton(editor,text=k[-1],variable=slot_var,value=k,command=change_slot,
                       indicatoron=False,selectcolor=white,relief='flat',bd=0,width=3,
                       font=bold,fg=blue,bg=editor['bg'],cursor='hand2').pack(side='left',padx=2,pady=6)
    label(editor,'Название',font,muted).pack(side='left',padx=px(8))
    title_entry=ttk.Entry(editor,textvariable=names[slot],font=font,width=19)
    title_entry.pack(side='left',expand=True,fill='x',ipady=px(3))
    def clear_slot():
        if confirm('Очистить этот набор? Изменения сохранятся после нажатия «Применить».'):
            choices[slot].clear()
            names[slot].set('Набор '+slot[-1])
            search.set('')
    ttk.Button(editor,text='Очистить',command=clear_slot).pack(side='right',padx=px(8))
    tools=row(3,pad=4)
    count=label(tools,'',bold)
    count.pack(side='left')
    search=tk.StringVar(dlg)
    find=ttk.Entry(tools,textvariable=search,width=19,font=font)
    find.pack(side='right',ipady=px(3))
    label(tools,'Поиск  ',font,muted).pack(side='right')
    panel=row(4,white,2,'nsew')
    tree=ttk.Treeview(panel,columns=('model','price'),show='headings',selectmode='browse',
                      style='Fal.Treeview',height=7)
    tree.tag_configure('alt',background='#F7F9FC')
    tree.heading('model',text='Модель или инструмент',anchor='w')
    tree.heading('price',text='Стоимость',anchor='w')
    tree.column('model',width=px(380),minwidth=px(200))
    tree.column('price',width=px(200),minwidth=px(155))
    scroll=ttk.Scrollbar(panel,command=tree.yview)
    scroll.pack(side='right',fill='y')
    tree.configure(yscrollcommand=scroll.set)
    tree.pack(side='left',fill='both',expand=True)
    tabs_by_name={}
    def refresh(*_):
        mode=selected.get()
        custom=choices[slot]
        if mode=='custom':
            editor.pack(fill='x')
        else:
            editor.pack_forget()
        for name,b in tabs_by_name.items():
            b.configure(bg=white if mode==name else tabs['bg'],fg=blue if mode==name else ink)
            b.repaint()
        members=custom if mode=='custom' else GROUPS.get(mode,[])
        count.configure(text='Выбрано · '+str(len(members)) if mode=='custom' else 'В наборе · '+str(len(members)))
        tree.delete(*tree.get_children())
        for mid in (CHOICES if mode=='custom' else members):
            if search.get().strip().casefold() not in (CHOICES[mid]+' '+mid).casefold():
                continue
            prefix=('☑  ' if mid in custom else '☐  ') if mode=='custom' else ''
            price=rate_text(data,mid) if data else ('Загрузка…' if busy else 'Загрузить цены' if credentials()[0] else 'Нужен ключ FAL')
            tree.insert('', 'end',iid=mid,values=('  '+prefix+CHOICES[mid], '  '+price),
                        tags=('alt',) if len(tree.get_children())%2 else ())
        if mode=='off':
            note('FAL выключен. Выберите набор выше, чтобы увидеть его модели.')
        elif not tree.get_children():
            note('Ничего не найдено. Измените запрос или очистите поиск.')
        else:
            note(('Нажмите на название для выбора. ' if mode=='custom' else 'ИИ выбирает модель по задаче и бюджету. ')+
                 ('Нажмите на цену для подробностей.' if data else 'Для цен введите ключ FAL и нажмите «Загрузить цены».'))
    def switch(name):
        selected.set(name)
        search.set('')
    for i,(name,title) in enumerate(MODES.items()):
        b=button(tabs,title,lambda n=name:switch(n))
        b.master.grid(row=0,column=i,sticky='ew',padx=2,pady=2)
        tabs.columnconfigure(i,weight=1,minsize=b.winfo_reqwidth()+px(17))
        tabs_by_name[name]=b
    search.trace_add('write',refresh)

    def poll():
        nonlocal busy,data,loaded_at
        try:
            credential,reply=messages.get_nowait()
        except queue.Empty:
            dlg.after(100,poll)
            return
        busy=False
        prices.configure(state='normal',text='Обновить цены')
        if credential!=credentials()[0]:
            refresh()
            return
        data=reply if reply.get('success') else {}
        loaded_at=time.monotonic()
        refresh()
        if not data:
            note('Цены не получены. Проверьте ключ FAL и подключение к сети.',True)
        else:
            note('Оценка за квадрат 1K или тариф за единицу. Нажмите на цену для подробностей.')
    def fetch():
        nonlocal busy
        if busy:
            return
        if selected.get()=='off':
            note('Сначала выберите набор.',True)
            return
        credential=credentials()[0]
        if not credential:
            note('Для загрузки цен введите ключ FAL в первую строку.',True)
            fields[0].focus_set()
            return
        busy=True
        prices.configure(state='disabled',text='Загрузка…')
        refresh()
        def worker():
            try:
                reply=load_rates(list(CHOICES),credential)
            except Exception:
                reply={}
            messages.put((credential,reply))
        threading.Thread(target=worker,daemon=True).start()
        dlg.after(100,poll)
    def invalidate(*_):
        data.clear()
        refresh()
    secret=tk.StringVar(dlg,value='')
    fields[0].configure(textvariable=secret)
    secret.trace_add('write',invalidate)
    def detail(mid):
        if not data:
            fetch()
            return
        from tkinter import messagebox
        lines=['Создание и правка · квадрат, быстро, PNG','']
        for k,r in sorted(data['examples'].get(mid,{}).items(),key=lambda v:float(v[0])):
            value=lambda op:money(r[op]) if r.get(op) is not None else r.get(op+'_reason','нет оценки')
            lines.append(str(round(float(k)*1024))+' × '+str(round(float(k)*1024))+'    '+value('create')+
                         ('   /   '+value('edit') if 'edit' in r else ''))
        if len(lines)==2:
            lines=[rate_text(data,mid)]
        messagebox.showinfo(CHOICES[mid],'\n'.join(lines)+'\n\nИтог зависит от запроса. Правка рассчитана на примере FAL.',parent=dlg)
    def toggle(mid):
        if selected.get()!='custom':
            return
        custom=choices[slot]
        if mid in custom:
            custom.remove(mid)
        else:
            custom.append(mid)
        tree.set(mid,'model','  '+('☑  ' if mid in custom else '☐  ')+CHOICES[mid])
        count.configure(text='Выбрано · '+str(len(custom)))
    def clicked(event):
        mid=tree.identify_row(event.y)
        if mid:
            if tree.identify_column(event.x)=='#2':
                detail(mid)
            else:
                toggle(mid)
    tree.bind('<ButtonRelease-1>',clicked)
    tree.bind('<space>',lambda e:toggle(tree.focus()) if tree.focus() else None)
    tree.bind('<Return>',lambda e:detail(tree.focus()) if tree.focus() else None)

    def save():
        global tier,limit,key,billing,last_stamp
        new=selected.get()
        if new=='off' and any(v.get().strip() for v in fields[:2]):
            note('Выберите «Авто» или «Мои наборы» для подключения FAL.',True)
            return
        try:
            cap=float(fields[2].get().replace(',','.'))
            if not .001<=cap<=10:
                raise ValueError()
        except ValueError:
            note('Порог должен быть от 0,001 до 10 USD.',True)
            return
        if new=='custom' and not choices[slot]:
            note('Отметьте хотя бы одну модель в пользовательском наборе.',True)
            return
        import sqlite3
        after={k:(names[k].get().strip() or 'Набор '+k[-1],choices[k]) for k in SLOTS}
        if any(len(title)>32 or not title.isprintable() for title,_ in after.values()):
            note('Название набора должно содержать до 32 символов.',True)
            return
        pair=credentials()
        if any(not v.isascii() or not v.isprintable() or any(c.isspace() for c in v) for v in pair if v):
            note('Проверьте ключи. Пробелы и переносы строк не допускаются.',True)
            return
        if forget.get() and not confirm('Удалить оба сохранённых ключа и оставить только новые значения?'):
            return
        try:
            values=write_sets(before,after) if before!=after else read_sets()
        except (OSError,ValueError,sqlite3.Error):
            note('Список изменился или недоступен. Закройте настройки и откройте снова.',True)
            return
        sync_sets(values)
        if new=='custom':
            new=slot
            if not GROUPS[new]:
                note('Набор пуст. Откройте настройки снова.',True)
                return
        try:
            save_access(pair,new,cap)
        except (ValueError,OSError):
            note('Windows не сохранила ключи. Проверьте доступ к профилю.',True)
            return
        last_stamp=access_stamp()
        tier,limit=new,cap
        key,billing=pair if tier!='off' else ('','')
        rate_cache.clear()
        if data and key:
            rate_cache.update(data=dict(data),at=loaded_at)
        pending.clear()
        inputs.clear()
        dlg.destroy()
    foot=row(6,pad=10)
    prices=button(foot,'Загрузить цены',fetch)
    prices.master.configure(width=px(150))
    prices.master.pack(side='left')
    button(foot,'Применить',save,True).master.pack(side='right')
    button(foot,'Отмена',dlg.destroy).master.pack(side='right',padx=px(8))
    dlg.bind('<Escape>',lambda e:dlg.destroy())
    dlg.protocol('WM_DELETE_WINDOW',dlg.destroy)
    if data:
        prices.configure(text='Обновить цены')
    refresh()
    dlg.update_idletasks()
    width=min(max(px(685),dlg.winfo_reqwidth()),dlg.winfo_screenwidth()-30)
    height=min(px(706),dlg.winfo_screenheight()-90)
    dlg.geometry(f'{width}x{height}')
    dlg.minsize(min(width,px(620)),min(height,px(545)))
    dlg.after_idle(fields[0].focus_set)
    dlg.wait_window()
    return inventory()


def inventory():
    return dict(tier=tier,active_name=LABELS[tier],set_names=LABELS,enabled=tier!='off',configured=bool(key),billing_configured=bool(billing),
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


def capabilities(mid):
    from bridge.native_photo import FIELDS
    row=catalog.MODEL_BY_ID.get(mid,{})
    op=next((k for k,v in specialists.SPECIAL.items() if v==mid),None)
    def controls(endpoint):
        fields=dict(FIELDS.get(endpoint,{}))
        for k in ('frame_count','frame_duration_ms','svg_model','num_images'):
            fields.pop(k,None)
        if not op:
            fields.pop('output_format',None)
        return fields
    low,high=(1,1) if op in ('layers','inpaint','clarity','upscale') else (
        (1,4) if op and op.endswith('_edit') else (0,4) if op=='ideogram' else (0,row.get('max_reference_images',0)))
    return dict(model_id=mid,active=mid in GROUPS.get(tier,[]),operation=op or 'image',
                reference_range=[low,high],mask_required=op=='inpaint',mask_supported=bool(row.get('supports_mask') or op=='inpaint'),
                sizes=row.get('resolutions',[]),size_kind=row.get('resolution_kind','native'),
                quality=[v['value'] for v in row.get('quality_options',[])],
                aspect_ratios=[v['value'] for v in catalog._model_ratios(row)] if row else [],
                formats=row.get('output_formats',[]),native=controls(mid),
                edit_native=controls(row.get('edit_endpoint',mid)),edit_endpoint=row.get('edit_endpoint'))


def plan_models(args):
    count=args.get('references',0)
    purpose=args.get('purpose','create')
    if type(count)!=int or not 0<=count<=16:
        return core.failure('invalid_reference_count')
    compatible=[]
    for mid in GROUPS.get(tier,[]):
        c=capabilities(mid)
        lo,hi=c['reference_range']
        if not lo<=count<=hi:
            continue
        op=c['operation']
        if purpose=='upscale':
            if op not in ('upscale','clarity'):
                continue
        elif purpose=='layers':
            if op!='layers':
                continue
        elif purpose=='mask':
            if not count or not c['mask_supported']:
                continue
        elif purpose in ('create','edit'):
            if (purpose=='edit')!=bool(count) or op in ('upscale','clarity','layers','inpaint'):
                continue
        else:
            return core.failure('invalid_purpose')
        if 'resolution' in args and args['resolution'] not in c['sizes']:
            continue
        compatible.append(mid)
    return dict(success=bool(compatible),models=compatible,price_checked=False,limit_usd=limit,inference_submitted=False)


def prepare(e,args,images,mask):
    mid=args['model_id']
    c=capabilities(mid)
    op=c['operation']
    native=args.get('native',{})
    allowed=c['edit_native'] if images else c['native']
    if not isinstance(native,dict) or set(native)-set(allowed):
        return core.failure('unsupported_model_control')
    if op!='image':
        if set(args)&{'quality','aspect_ratio','resolution','output_format'}:
            return core.failure('specialist_uses_native_size_and_quality')
        return specialists.prepare(op,args['prompt'],images,native,limit,mask)
    settings=dict(catalog.DEFAULT_SETTINGS,model=mid,quality=args.get('quality','fast'),
                  output_format=args.get('output_format','png'),
                  aspect_ratio=args.get('aspect_ratio','square'),max_estimate_usd=limit)
    return e.prepare(args['prompt'],settings=settings,images=images,mask=mask,native=native,
                     requested_resolution=args.get('resolution'))


def image_library(args):
    """Offer only files explicitly selected by the user. Handles expire locally."""
    count=args.get('count',1)
    if type(count)!=int or not 1<=count<=16:
        return core.failure('invalid_reference_count')
    files=pick(count)
    inputs.clear()
    for data in files:
        inputs[secrets.token_hex(24)]=(time.monotonic()+1800,data)
    return dict(success=True,handles=list(inputs),expires_seconds=1800,inference_submitted=False)


def selected_input(handle):
    if not isinstance(handle,str) or handle not in inputs:
        raise ValueError('unknown_reference_handle')
    deadline,value=inputs[handle]
    if deadline<time.monotonic():
        inputs.pop(handle,None)
        raise ValueError('expired_reference_handle')
    return value


def active_rates():
    now=time.monotonic()
    if now-rate_cache.get('at',-601)<600 and rate_cache.get('data'):
        data=rate_cache['data']
    else:
        data=load_rates(list(CHOICES),key)
        if data.get('success'):
            rate_cache.update(data=data,at=now)
    ids=set(GROUPS[tier])
    ids.update(catalog.MODEL_BY_ID[m]['edit_endpoint'] for m in GROUPS[tier]
               if catalog.MODEL_BY_ID.get(m,{}).get('edit_endpoint'))
    rates={k:v for k,v in data.get('rates',{}).items() if k in ids}
    return dict(success=bool(rates),rates=rates,examples={k:v for k,v in data.get('examples',{}).items() if k in ids},
                missing=sorted(ids-set(rates)),inference_submitted=False)


def quote(args):
    mid=args['model_id']
    prompt=args['prompt']
    handles=args.get('reference_handles',[])
    if not isinstance(handles,list) or (handles and 'references' in args):
        return core.failure('ambiguous_references')
    count=args.get('references',len(handles))
    if mid not in GROUPS[tier]:
        return core.failure('outside_selected_set')
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>4000 or type(count)!=int or not 0<=count<=16:
        return core.failure('invalid_request')
    c=capabilities(mid)
    op=c['operation']
    lo,hi=c['reference_range']
    if not lo<=count<=hi:
        return core.failure('incompatible_reference_count')
    want_mask=c['mask_required'] or args.get('mask',False) or 'mask_handle' in args
    if type(want_mask)!=bool:
        return core.failure('invalid_mask')
    if want_mask and (not count or not c['mask_supported']):
        return core.failure('incompatible_mask')
    options=json.dumps(args.get('native',{}),ensure_ascii=False)
    if len(options)>4000:
        return core.failure('native_controls_too_long')
    if not confirm(f'Отправить в FAL текст и выбранные файлы для оценки без генерации?\n{CHOICES[mid]} · фото {count} · маска {"да" if want_mask else "нет"} · {options}\n\n{prompt}'):
        return core.failure('cancelled')
    try:
        images=[selected_input(h) for h in handles] if handles else (pick(count) if count else [])
        mask=selected_input(args['mask_handle']) if 'mask_handle' in args else pick(1,True)[0] if want_mask else None
        if mask and not mask.startswith('data:image/png;base64,'):
            return core.failure('mask_must_be_png')
    except ValueError:
        return core.failure('invalid_or_expired_files')
    if sum(map(len,images))+len(mask or '')>28_000_000:
        return core.failure('references_too_large')
    ticket=secrets.token_hex(32)
    e=engine(ticket)
    try:
        plan=prepare(e,args,images,mask)
    except ValueError as exc:
        return core.failure(str(exc))
    if 'error_type' in plan:
        return plan
    payload=dict(plan['payload'])
    if op not in ('upscale','recraft'):
        payload['sync_mode']=False
    try:
        estimate=e.client.quote(payload,model=plan['model'],max_estimate_usd=10)
    except core.SafeError as exc:
        purpose=('mask' if want_mask else 'upscale' if op in ('clarity','upscale') else
                 'layers' if op=='layers' else 'edit' if count else 'create')
        req=dict(purpose=purpose,references=count)
        if 'resolution' in args:
            req['resolution']=args['resolution']
        return core.failure(str(exc),inference_submitted=False,
                            unpriced_alternatives=[m for m in plan_models(req).get('models',[]) if m!=mid])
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
    if __name__=='__main__':
        refresh_access()
    if name=='fal_inventory':
        return inventory()
    if name=='fal_settings':
        return configure()
    if name=='fal_capabilities':
        return capabilities(args['model_id']) if args['model_id'] in CHOICES else core.failure('unknown_model')
    if name=='fal_plan':
        return plan_models(args)
    if tier=='off' or not key:
        return core.failure('open_fal_settings')
    if name=='fal_rates':
        return active_rates()
    if name=='fal_import':
        return image_library(args)
    if name=='fal_quote':
        return quote(args)
    ticket=args['ticket']
    if not isinstance(ticket,str) or not re.fullmatch('[a-f0-9]{64}',ticket):
        return core.failure('invalid_ticket')
    if name=='fal_generate' and ticket in pending:
        deadline,e,plan,images,mask,estimate=pending.pop(ticket)
        if time.monotonic()>deadline:
            return core.failure('expired')
        extra=json.dumps(plan.get('native',{}),ensure_ascii=False)
        if not confirm(f"Разрешить одну платную отправку FAL?\n{plan['model']} · {LABELS[tier]}\nОценка {estimate['estimated_usd']} USD · с резервом {cost_policy.cost(estimate)} USD\nФактическое списание может отличаться. Фото {len(images)}. Маска: {bool(mask)}.\n{extra}\n{plan['settings']['aspect_ratio']} · {plan['settings']['resolution']} · {plan['settings']['quality']}\n\n{plan['payload']['prompt']}"):
            return core.failure('cancelled')
        # Shared engine checks quote equality, revocation and durable reservation before POST.
        if __name__=='__main__' and access_stamp()!=last_stamp:
            return core.failure('settings_changed_request_new_confirmation')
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
    'fal_inventory':('Local catalogue and active selection. In auto, choose a compatible model by task and user budget. In custom slots use only active models. No network.',{},[]),
    'fal_settings':('Open local user settings to enable or disable FAL, choose models and enter keys privately.',{},[]),
    'fal_capabilities':('Inspect supported fields and constraints before quoting. No network.',
                        {'model_id':{'type':'string','enum':list(CHOICES)}},['model_id']),
    'fal_plan':('Filter active models locally by purpose and image count, without submission.',
                {'purpose':{'type':'string','enum':['create','edit','mask','upscale','layers']},
                 'references':{'type':'integer','minimum':0,'maximum':16},'resolution':{'type':'integer'}},['purpose']),
    'fal_import':('Let the user pick 1–16 pictures locally for reuse for 30 minutes. Replaces prior handles. No upload.',
                  {'count':{'type':'integer','minimum':1,'maximum':16}},[]),
    'fal_rates':('Read active unit prices and square estimates. Uses no personal files or inference.',{},[]),
    'fal_quote':('Preview one operation with active model_id and optional reference_handles. No inference. Only the latest successful ticket is usable.',
        {'model_id':{'type':'string','enum':list(CHOICES)},'prompt':{'type':'string','minLength':1,'maxLength':4000},
         'quality':{'type':'string','enum':['fast','balanced','high','low','medium','auto']},
         'native':{'type':'object','description':'Reviewed controls for the selected operation from fal_capabilities only.'},
         'reference_handles':{'type':'array','items':{'type':'string'},'maxItems':16,'description':'Ordered handles from fal_import instead of references count.'},
         'mask_handle':{'type':'string','description':'PNG mask handle from fal_import.'},
         'mask':{'type':'boolean','description':'Select a lossless PNG mask for the first image.'},
         'output_format':{'type':'string','enum':['png','jpeg','webp']},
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
                    capabilities={'tools':{}},serverInfo={'name':'fal-studio','version':'0.2.0'})
    if method=='ping':
        return {}
    if method=='tools/list':
        return {'tools':[dict(name=n,description=d,inputSchema=dict(type='object',properties=p,required=r,additionalProperties=False),
                              annotations=dict(readOnlyHint=n in ('fal_inventory','fal_plan','fal_capabilities'),openWorldHint=n not in ('fal_inventory','fal_settings','fal_plan','fal_capabilities','fal_import'),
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
