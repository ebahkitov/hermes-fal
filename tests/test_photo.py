import importlib
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from test_core import core, FakeClient

batch = importlib.import_module(core.__package__+'.batch')
studio = importlib.import_module(core.__package__+'.studio')
catalog = importlib.import_module(core.__package__+'.catalog')


class Photo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.j = core.Journal(Path(tmp.name))
        self.c = FakeClient()
        self.notices = []
        self.e = core.Engine(self.c, self.j, lambda n: self.notices.append(n) or 'accept', 'photo')
        self.s = dict(catalog.DEFAULT_SETTINGS, model='fal-ai/flux/schnell')
        self.items = [('fox',None),('owl',None)]

    def go(self, active=lambda: True):
        return batch.run_batch(self.e, self.items, self.s, 'a', active)

    def posts(self):
        return [p for method, _, p in self.c.calls if method == 'POST']

    def test_static_svg(self):
        from importlib import import_module
        safe=import_module(core.__package__+'.privacy').safe_svg
        def image(body):
            return b'<svg xmlns="http://www.w3.org/2000/svg" width="32" height="48">'+body+b'</svg>'
        cleaned,size=safe(image(b'<path d="M1 1L4 2" fill="#abc" />'))
        self.assertEqual(size,(32,48))
        self.assertIn(b'<path',cleaned)
        for payload in [b'<script/>',b'<g onclick="run()"/>',b'<image href="https://example.com"/>',
                        b'<path fill="url(https://example.com)"/>',b'<style/>',b'<foreignObject/>']:
            with self.assertRaises(ValueError):
                safe(image(payload))

    def test_schedule_only_for_reviewed_rates_and_full_inputs(self):
        c=core.Client('fixture')
        def price(model,body,unit,amount,error='estimate_not_supported'):
            row=dict(unit=unit,currency='USD',unit_price=amount)
            with patch.object(c,'validate_request'),patch.object(core,'preflight',return_value=dict(ok=True,prices=[row])),patch.object(core,'input_estimate',side_effect=core.PreflightError(error)):
                return c.quote(body,model,1)
        self.assertEqual(price(core.SPECIAL['ideogram'],dict(rendering_speed='QUALITY',num_images=2),'images',.03)['estimated_usd'],.18)
        self.assertEqual(price(core.SPECIAL['recraft'],dict(style='vector_illustration'),'images',.04)['estimated_usd'],.08)
        for unit,amount,err in [('images',.04,'estimate_partial'),('units',.04,'estimate_not_supported'),('images',.07,'estimate_not_supported')]:
            with self.assertRaises(core.SafeError):
                price(core.SPECIAL['recraft'],{},unit,amount,err)
        with self.assertRaises(core.SafeError):
            price(core.SPECIAL['clarity'],dict(image_url='not an image',upscale_factor=2),'megapixels',.03)
        with self.assertRaises(core.SafeError):
            price('openai/gpt-image-2',{},'units',1)
        with patch.object(c,'validate_request'),patch.object(core,'preflight',return_value=dict(ok=True,prices=[dict(unit='units',unit_price=1,currency='USD')])),patch.object(core,'input_estimate',return_value=dict(estimated_usd=.008645,planning_usd=.01729)):
            model='openai/gpt-image-2.6/flare/text-to-image'
            self.assertEqual(c.quote(dict(output_format='gif'),model,.1)['planning_usd'],.06916)
            with self.assertRaises(core.SafeError):
                c.quote(dict(output_format='gif'),model,.04)

    def test_partial_job_no_resubmit(self):
        actual=self.c.request
        def respond(*a):
            r=actual(*a)
            if 'images' in r:
                r['images']=r['images'][:1]
                r['has_nsfw_concepts']=[False]
            return r
        self.c.request=respond
        settings=dict(self.s,num_images=2)
        for _ in range(2):
            r=self.e.generate('sun',settings=settings,request_token='two')
            self.assertTrue(r['partial'])
            self.assertEqual(len(r['images']),1)
            self.assertFalse(r['retry_generation'])
        self.assertEqual(len(self.posts()),1)

    def test_controls(self):
        render=importlib.import_module(core.__package__+'.render')
        row=catalog.MODEL_BY_ID['fal-ai/nano-banana-2']
        opts={'history':['first edit','first reply']}
        render.check(opts,row,None,{},True,None)
        for value in (opts,{'history':[]}):
            p={'payload':{}}
            render.apply(p,value)
            self.assertEqual(bool(p['payload'].get('history')),bool(value['history']))
        with self.assertRaises(ValueError):
            render.check(opts,row,None,{},False,None)
        with self.assertRaises(ValueError):
            render.check({'colors':['#12345g']},row,'recraft',{},False,None)
        gpt=dict(self.s,model='openai/gpt-image-2.6/flare/text-to-image')
        r=self.e.prepare('sun',settings=gpt,native={'output_format':'gif','frame_count':16})
        self.assertEqual(r['error_type'],'gif_frame_pixel_budget')
        r=self.e.prepare('sun',settings=gpt,native={'output_format':'gif','frame_count':4,'frame_duration_ms':100})
        self.assertEqual(r['payload']['frame_count'],4)
        r=self.e.prepare('sun',settings=gpt,native={'output_format':'svg','svg_model':'gpt-5.5'})
        self.assertEqual(r['payload']['svg_model'],'gpt-5.5')

    def test_psd_local(self):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest('Pillow optional for PSD')
        psd=importlib.import_module(core.__package__+'.psd')
        paths=[self.j.path.parent/x for x in ('base.png','front.png')]
        Image.new('RGBA',(12,12),'blue').save(paths[0])
        layer=Image.new('RGBA',(12,12))
        layer.putpixel((1,1),(255,0,0,255))
        layer.save(paths[1])
        result=psd.write_layers(self.j.path.parent,paths)
        with Image.open(result['psd']) as doc:
            self.assertEqual(doc.n_frames,2)
            self.assertEqual(doc.getpixel((1,1))[:3],(255,0,0))
            self.assertEqual(doc.getpixel((0,0))[:3],(0,0,255))
            doc.seek(2)
            self.assertEqual(doc.convert('RGBA').getpixel((0,0))[3],0)
        self.assertFalse(psd.export(self.j,'other',['unknown'])['success'])
        Image.new('RGBA',(5,12)).save(paths[0])
        with self.assertRaises(ValueError):
            psd.write_layers(self.j.path.parent,paths)

    def test_batch_is_explicit_and_deduplicated(self):
        result = self.go()
        self.assertTrue(result['success'], result)
        self.assertEqual(len(self.notices),1)
        self.assertIn('owl',self.notices[0])
        self.assertIsNone(self.j.consent_state('photo')[0])
        self.assertEqual(self.go()['results'],result['results'])
        self.assertEqual(len(self.posts()),2)
        self.assertTrue(all(p['enable_safety_checker'] for p in self.posts()))

    def test_batch_edit_separates_sources(self):
        self.s['model'] = 'fal-ai/flux-2/klein/9b'
        self.items = [('change light','data:image/png;base64,'+s) for s in ['AA==','AQ==']]
        self.assertTrue(self.go()['success'])
        self.assertEqual([p['image_urls'] for p in self.posts()], [[x[1]] for x in self.items])

    def test_decline(self):
        self.e.consent = lambda n: 'decline'
        self.assertFalse(self.go()['success'])
        self.assertFalse(self.posts())

    def test_stop_after_first(self):
        self.assertEqual(self.go(lambda: not self.posts())['stopped_at'],2)
        self.assertEqual(len(self.posts()),1)

    def test_revoke(self):
        self.e.consent = lambda n: self.j.revoke_consent('photo') or 'accept'
        self.assertFalse(self.go()['success'])
        self.assertFalse(self.posts())

    def test_no_partial_on_bad_last_item(self):
        self.items[1]=('photo 8K',None)
        self.assertFalse(self.go()['success'])
        self.assertFalse(self.posts())

    def test_aggregate_limit(self):
        studio.run(self.j,'photo',dict(action='options',remember=False,cap=.001),'')
        self.assertEqual(self.go()['error_type'],'batch_over_monthly_limit')
        self.assertFalse(self.posts())

    def test_input_mp_count(self):
        client = core.Client('fixture')
        row = dict(unit='megapixels',currency='USD',unit_price=.011)
        with patch.object(client,'validate_request'),patch.object(core,'preflight',return_value=dict(ok=True,prices=[row])):
            p = dict(image_size=dict(width=512,height=512),image_urls=['one'])
            self.assertEqual(client.quote(p,'fal-ai/flux-2/klein/9b/edit',.022)['planning_usd'],.022)

    def test_price_change_after_consent(self):
        def changed(n):
            self.c.unit_price = .012
            return 'accept'
        self.e.consent = changed
        self.assertEqual(self.go()['error_type'],'batch_quote_or_settings_changed')
        self.assertFalse(self.posts())

    def test_missing_receipt_never_continues_or_reposts(self):
        self.c.submit_error=True
        for _ in range(2):
            r=self.go()
            self.assertEqual(r['stopped_at'],1)
            self.assertEqual(r['error_type'],'submission_unknown_do_not_resubmit')
        self.assertEqual(len(self.posts()),1)

    def test_new_specialists(self):
        special=importlib.import_module(core.__package__+'.specialists')
        for op in ('inpaint','clarity'):
            mask='mask' if op=='inpaint' else None
            p=special.prepare(op,'sample',['photo'],{},.03,mask)
            self.assertEqual(p['payload']['image_url'],'photo')
            self.assertTrue(p['payload']['enable_safety_checker'])
            self.assertEqual(p['payload'].get('mask_url'),mask)
            self.assertEqual(p['requires_nsfw_flags'],op=='inpaint')
            with self.assertRaises(ValueError):
                special.prepare(op,'sample',['photo'],{},.03,None if mask else 'mask')
        self.assertFalse(special.one_time_available('custom',['a'],{'pro':[special.SPECIAL['layers']]},special.SPECIAL['layers']))

    def test_external_tool_requires_fresh_consent(self):
        special=importlib.import_module(core.__package__+'.specialists')
        Budget=importlib.import_module(core.__package__+'.cost_policy').Budget
        self.e.budget=Budget(.2,lambda:True,scope=('chat-consent','chat terms'))
        refs=['data:image/png;base64,AA==']
        prepared=special.prepare('layers','split',refs,{},.03)
        prepared['outside_stack']=True
        self.e.consent=lambda msg:self.notices.append(msg) or 'decline'
        self.assertEqual(self.e._submit(prepared,'declined',refs,None)['error_type'],'cost_consent_declined')
        self.assertIn('вне набора',self.notices[0])
        self.assertEqual(self.posts(),[])
        self.e.consent=lambda msg:self.notices.append(msg) or 'accept'
        self.assertTrue(self.e._submit(prepared,'accept',refs,None)['success'])
        self.assertTrue(self.e._submit(prepared,'accept',refs,None)['success'])
        self.assertEqual(len(self.posts()),1)
        self.assertIsNone(self.j.consent_state('photo')[0])
        self.c.price_changed=True
        self.c.quotes=0
        self.assertEqual(self.e._submit(prepared,'new',refs,None)['error_type'],'price_changed_request_new_confirmation')
        self.assertEqual(len(self.posts()),1)

    def test_profile_budget_is_atomic_and_separate_from_chat(self):
        setcap=lambda old,new:studio.profile_summary(self.j,dict(previous_cap=old,profile_cap=new))
        self.assertEqual(setcap(None,0)['cap'],0)
        self.assertFalse(self.e.generate('test',settings=self.s,request_token='blocked')['success'])
        self.assertEqual(self.posts(),[])
        with self.assertRaises(ValueError):
            setcap(None,1)
        with self.assertRaises(ValueError):
            setcap(0,-1)
        setcap(0,.006)
        self.assertTrue(self.e.generate('test',settings=self.s,request_token='approved')['success'])
        other=core.Engine(self.c,self.j,lambda n:'accept','other')
        self.assertFalse(other.generate('other',settings=self.s,request_token='second')['success'])
        summary=studio.profile_summary(self.j)
        self.assertEqual(summary['month'],.006)
        self.assertEqual(len(summary['recent']),1)
        self.assertNotIn('prompt',summary['recent'][0])
        self.assertIsNone(studio.options(self.j,'other')['cap'])
        self.assertIsNone(setcap(.006,None)['cap'])
        self.assertTrue(other.generate('other',settings=self.s,request_token='third')['success'])

    def test_layer_consent(self):
        special=importlib.import_module(core.__package__+'.specialists')
        refs=['data:image/png;base64,AA==']
        prepared=special.prepare('layers','separate',refs,{'num_layers':4},.2)
        self.e._submit(prepared,'id',refs,None)
        self.assertIn('qwen-image-layered',self.notices[0])

    def test_exact_two_photo_limit_and_once(self):
        from unittest.mock import Mock
        Budget=importlib.import_module(core.__package__+'.cost_policy').Budget
        self.e.budget=Budget(.2,lambda:True)
        self.s.update(model='fal-ai/flux-2/klein/9b',max_estimate_usd=.03,resolution=512)
        refs=['data:image/png;base64,AA==','data:image/png;base64,AQ==']
        real=core.Client('fixture')
        row=dict(unit='megapixels',currency='USD',unit_price=.011)
        def run(token):
            return self.e.generate('two photos',images=refs,settings=self.s,request_token=token)
        with patch.object(real,'validate_request'),patch.object(core,'preflight',return_value=dict(ok=True,prices=[row])),patch.object(self.c,'quote',side_effect=real.quote):
            self.e.consent=Mock(return_value='decline')
            result=run('deny')
            self.assertEqual(result['error_type'],'cost_consent_declined',result)
            self.assertEqual((result['planning_usd'],result['excess_usd']),(.033,.003))
            notice=self.e.consent.call_args.args[0]
            self.assertIn('$0.003',notice)
            self.assertNotIn('следующие',notice)
            self.assertFalse(self.posts())
            self.e.consent=Mock(return_value='accept')
            self.assertTrue(run('yes')['success'])
            self.assertTrue(run('yes')['success'])
            self.assertEqual(len(self.posts()),1)
            self.assertFalse(self.j.consent_status('photo'))
            self.assertTrue(run('new')['success'])
            self.assertEqual(self.e.consent.call_count,2)
            self.e.budget=Budget(.03,lambda:True)
            self.assertEqual(run('hard')['error_type'],'estimate_exceeds_local_limit')
            self.assertEqual(len(self.posts()),2)
            self.assertEqual(self.e.consent.call_count,2)
            self.assertEqual(self.s['max_estimate_usd'],.03)

    def test_cheaper_and_repeat(self):
        Budget=importlib.import_module(core.__package__+'.cost_policy').Budget
        self.s.update(max_estimate_usd=.003,resolution=512)
        other=dict(self.s,model='fal-ai/flux-2/klein/9b')
        self.e.budget=Budget(.2,lambda:True,(other,))
        quote=self.c.quote
        def pricing(payload,model,max_estimate_usd):
            self.c.unit_price=.002 if model==other['model'] else .006
            return quote(payload,model,max_estimate_usd)
        self.c.quote=pricing
        for _ in range(2):
            r=self.e.generate('fox',settings=self.s,request_token='choose')
            self.assertTrue(r['success'],r)
        self.assertEqual(self.c.latest_model,other['model'])
        self.assertEqual(len(self.notices),1)
        self.assertIn('более дешёвая',self.notices[0])
        self.assertFalse(self.j.consent_status('photo'))
        self.assertEqual(len(self.posts()),1)
        self.assertTrue(self.go()['success'])
        self.assertEqual(self.c.latest_model,other['model'])
        self.assertEqual(len(self.posts()),3)

    def test_one_time_price_or_settings_change(self):
        Budget=importlib.import_module(core.__package__+'.cost_policy').Budget
        self.s.update(max_estimate_usd=.003,resolution=512)
        self.e.budget=Budget(.2,lambda:True)
        self.c.price_changed=True
        r=self.e.generate('fox',settings=self.s,request_token='one')
        self.assertEqual(r['error_type'],'price_changed_request_new_confirmation')
        self.c.price_changed=False
        self.e.budget=Budget(.2,iter([True,False]).__next__)
        r=self.e.generate('owl',settings=self.s,request_token='two')
        self.assertFalse(r['success'])
        self.assertFalse(self.posts())

    def test_book_order_only(self):
        policy=importlib.import_module(core.__package__+'.cost_policy')
        self.e.budget=policy.Budget(.2,lambda:True,scope=('never','future'))
        before=self.j.consent_state('photo')
        for limit in [True,0,-1,.000001,float('nan')]:
            result=batch.run_batch(self.e,self.items,self.s,'x',lambda:True,order_usd=limit)
            self.assertEqual(result['error_type'],'batch_order_limit')
        self.assertFalse(self.posts())
        self.assertFalse(self.notices)
        self.assertTrue(batch.run_batch(self.e,self.items,self.s,'y',lambda:True,order_usd=1)['success'])
        self.assertEqual(before,self.j.consent_state('photo'))
        self.assertEqual(len(self.notices),1)
        self.assertNotIn('future',self.notices[0])

    def test_scope_and_two_results(self):
        policy=importlib.import_module(core.__package__+'.cost_policy')
        groups=dict(catalog.PHOTO_SETS,custom=[])
        scope=policy.chat_scope(groups,dict(catalog.PHOTO_CAPS,custom=.03),.2,None)
        self.e.budget=policy.Budget(.2,lambda:True,scope=scope)
        self.s.update(model='fal-ai/flux-2/klein/9b',max_estimate_usd=.03)
        pair=['data:image/png;base64,AA==','data:image/png;base64,AQ==']
        self.items=[('edit',pair),('edit',pair[::-1])]
        self.assertTrue(self.go()['success'])
        self.assertEqual(len(self.posts()),2)
        self.assertTrue(self.j.consent_status('photo'))
        self.s.update(model='fal-ai/flux/schnell',max_estimate_usd=.1)
        self.assertTrue(self.e.generate('sun',settings=self.s,request_token='next')['success'])
        self.assertEqual(len(self.notices),1)
        self.j.revoke_consent('photo')
        self.assertTrue(self.e.generate('moon',settings=self.s,request_token='again')['success'])
        self.assertEqual(len(self.notices),2)

    def test_price_summary(self):
        policy=importlib.import_module(core.__package__+'.cost_policy')
        result=dict(success=True,results=[dict(success=True,request_id=k,estimated_cost=dict(estimated_usd=.033)) for k in ('one','two')])
        policy.price_summary(result,lambda ids:dict(status='partial',cost_total='.01'))
        self.assertIn('0.066',result['price_summary'])
        self.assertNotIn('billed_usd',result)
        policy.price_summary(result,lambda ids:dict(status='ok',cost_total='0.061'))
        self.assertIn('0.061',result['price_summary'])
        self.assertEqual(result['billed_usd'],'0.061')

    def test_confirmed_receipts_survive_restart(self):
        policy=importlib.import_module(core.__package__+'.cost_policy')
        def read(ids):
            return dict(status='ok',cost_total='0.03',events=[
                dict(request_id='a',cost_total='0.01'),dict(request_id='b',cost_total='0.02')])
        self.assertEqual(policy.receipts(self.j,'chat',['a','b'],read)['cost_total'],'0.03')
        reopened=core.Journal(self.j.path.parent)
        self.assertEqual(policy.receipts(reopened,'chat',['b'],self.fail)['cost_total'],'0.02')
        self.assertNotIn('cost_total',policy.receipts(reopened,'other',['b'],lambda ids:{}))
        self.assertNotIn('cost_total',policy.receipts(reopened,'chat',['c'],read))

    def test_common_operations(self):
        routing=importlib.import_module(core.__package__+'.routing')
        special=importlib.import_module(core.__package__+'.specialists')
        groups=routing.factory_sets()
        self.assertEqual(groups['custom'],[])
        for name in ('economy','standard','pro'):
            self.assertTrue(all(special.SPECIAL[k] in groups[name] for k in ('layers','inpaint','clarity')))
            self.assertTrue(routing.plan(self.s,{'references':4},groups[name],name)['success'])
        self.assertTrue(routing.geometry_notice('fal-ai/flux-2/klein/9b/edit'))

    def test_tiers(self):
        rows=catalog.model_catalog()
        ids=[i for group in catalog.PHOTO_SETS.values() for i in group]
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(set(ids),{r['id'] for r in rows if r.get('photo_set')})
        for name in ('economy','standard','pro'):
            self.assertTrue(any(r.get('photo_set')==name and r.get('editing') for r in rows))
