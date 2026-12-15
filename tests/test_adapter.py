"""Hermes adapter contracts with tiny API stubs; no Hermes install or network needed.

Run from the repository root: python -m unittest discover -s tests
"""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


FIXTURE_KEY = 'adapter-fixture-token-not-a-real-key'


class CaptureContext:
    def __init__(self):
        self.tools = {}
        self.rpcs = {}
        self.skills = []
        self.providers = []
        self.config = {}
        self.reads = []
        self.writes = []
        self.hooks = {}
        self.middleware = {}

    def register_hook(self, name, handler):
        self.hooks[name] = handler

    def register_middleware(self, name, handler):
        self.middleware[name] = handler

    def register_tool(self, **registration):
        self.tools[registration['name']] = registration

    def register_rpc(self, name, handler):
        self.rpcs[name] = handler

    def register_skill(self, *args, **kwargs):
        self.skills.append((args, kwargs))

    def register_image_gen_provider(self, provider):
        self.providers.append(provider)

    def get_config(self, key, default=None):
        # Native Hermes reserves these routing keys. A regression must fail here,
        # rather than returning a fake value that masks a production RPC error.
        if key in {'model', 'provider'}:
            raise AssertionError('reserved native configuration key: ' + key)
        self.reads.append(key)
        return self.config.get(key, default)

    def set_config(self, key, value):
        if not key.startswith('generation_'):
            raise AssertionError('unscoped generation default: ' + key)
        self.writes.append((key, value))
        self.config[key] = value


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.secret = Mock(return_value=FIXTURE_KEY)
        self.no_human = Mock(return_value=False)
        self.autonomous_turn = Mock(return_value=False)
        self.native_consent = Mock(return_value='accept')

        agent = types.ModuleType('agent')
        agent.__path__ = []
        provider_api = types.ModuleType('agent.image_gen_provider')
        provider_api.ImageGenProvider = type('ImageGenProvider', (), {})
        secrets_api = types.ModuleType('agent.secret_scope')
        secrets_api.get_secret = self.secret
        approval = types.ModuleType('approval')
        approval.__path__ = []
        context = types.ModuleType('approval.context')
        context.get_current_session_key = lambda: 'agent:main:local:dm:chat-authoritative'
        context._no_user_can_answer = self.no_human
        context._is_unattended_turn_approval_context = self.autonomous_turn
        context._approval_tool_call_id = types.SimpleNamespace(get=lambda: 'native-tool-call-id')
        approval.context = context
        prompt = types.ModuleType('approval.prompt')
        prompt.request_elicitation_consent = self.native_consent
        constants = types.ModuleType('hermes_constants')
        constants.get_hermes_home = lambda: self.home

        stubs = {
            'agent': agent, 'agent.image_gen_provider': provider_api,
            'agent.secret_scope': secrets_api, 'approval': approval,
            'approval.context': context, 'approval.prompt': prompt,
            'hermes_constants': constants,
        }
        self.enterContext(patch.dict(sys.modules, stubs))
        # Even a mistakenly introduced network call must fail this suite locally.
        self.network = self.enterContext(patch('urllib.request.OpenerDirector.open',
            side_effect=AssertionError('Adapter tests must never contact a service')))
        root = Path(__file__).resolve().parents[1]
        name = '_fal_adapter_contract_fixture'
        spec = importlib.util.spec_from_file_location(name, root / '__init__.py',
            submodule_search_locations=[str(root)])
        self.adapter = importlib.util.module_from_spec(spec)
        sys.modules[name] = self.adapter
        spec.loader.exec_module(self.adapter)
        self.discovery = Mock()
        self.discovery.snapshot.return_value={'enabled_ids':['google/nano-banana-3']}
        self.enterContext(patch.object(self.adapter,'catalog_service',return_value=self.discovery))
        self.enterContext(patch.object(self.adapter,'price_preview',return_value=None))
        self.context_api = context
        self.ctx = CaptureContext()
        self.adapter.register(self.ctx)

    def tearDown(self):
        self.network.assert_not_called()

    def generation(self, args):
        return json.loads(self.ctx.tools['fal_safe_generate']['handler'](args))

    def test_auto_and_five_named_sets(self):
        import copy
        rpc=self.ctx.rpcs
        get=lambda:rpc['catalog.get']({'stacks_only':True})['menu']
        old=get()
        self.assertEqual(len(old['groups']['auto']),27)
        sid='chat-authoritative'
        switch=lambda t,s=sid:rpc['settings.set'](dict(scope='chat',stack=t),session_id=s)
        switch('auto')
        with self.assertRaises(ValueError):
            switch('custom1')
        menu=copy.deepcopy(old)
        for i in range(1,6):
            slot='custom'+str(i)
            menu['names'][slot]='Фото '+str(i)
            menu['groups'][slot]=[old['groups']['auto'][i]]
        save=lambda m,p:rpc['catalog.set'](dict(menu=m,prior_menu=p))
        save(menu,old)
        self.assertEqual(get(),menu)
        with self.assertRaises(ValueError):
            save(menu,old)
        for k in menu['names']:
            self.assertEqual(switch(k)['stack'],k)
            info=json.loads(self.ctx.tools['fal_safe_photo']['handler'](dict(operation='inventory')))
            self.assertEqual(info['tier'],k)
            self.assertEqual(info['sets'][k],menu['groups'][k])
            self.assertEqual(info['set_names'],menu['names'])
        switch('auto','other')
        self.assertEqual(rpc['settings.get']({},session_id=sid)['stack'],'custom5')
        bad=copy.deepcopy(menu)
        bad['groups']['custom5']=[]
        with self.assertRaises(ValueError):
            save(bad,menu)
        switch('auto')
        save(bad,menu)
        self.assertEqual(get(),bad)
        with self.assertRaises(ValueError):
            switch('custom5')

    def test_auto_does_not_ignore_render_or_native(self):
        sid='chat-authoritative'
        self.ctx.rpcs['settings.set'](dict(scope='chat',stack='auto'),session_id=sid)
        with patch.object(self.adapter.Client,'quote',return_value=dict(estimated_usd=.01,planning_usd=.02)) as quote:
            def preview(**kw):
                result=self.generation(dict(prompt='blue',quote_only=True,**kw))
                self.assertTrue(result['success'],result)
                self.assertFalse(result['inference_submitted'])
                return result
            self.assertEqual(preview(render={'quality':'xhigh'})['quality'],'xhigh')
            self.assertEqual(preview(native={'output_format':'gif'})['frame_count'],4)
            self.assertEqual(preview(native={'output_format':'svg'})['output_format'],'svg')
            result=preview(operation='ideogram',render={'width':1024,'height':1024,'palette':'MAGIC'})
            self.assertEqual(result['width'],1024)
            self.assertEqual(quote.call_args.args[0]['color_palette'],{'name':'MAGIC'})
            preview(operation='recraft',render={'colors':['#123456']})
            self.assertNotIn('sync_mode',quote.call_args.args[0])
            self.assertEqual(quote.call_args.args[0]['colors'],[dict(r=18,g=52,b=86)])
            result=preview(model_id='openai/gpt-image-2.6/flare/text-to-image',
                           requested_resolution=3840,render={'width':3840,'height':2048})
            self.assertEqual(result['width'],3840)
            self.assertFalse(self.generation(dict(prompt='blue',quote_only=True,
                model_id='fal-ai/flux/schnell',render={'quality':'xhigh'}))['success'])

    def test_exact_quote_and_controls(self):
        sid='chat-authoritative'
        self.ctx.rpcs['settings.set'](dict(scope='chat',stack='auto'),session_id=sid)
        model='openai/gpt-image-2.6/flare/text-to-image'
        engine=self.adapter.Engine(Mock(),self.adapter.Journal(self.adapter.data_directory()),lambda n:'decline',sid)
        engine.client.quote.return_value=dict(estimated_usd=.01,planning_usd=.02)
        with patch.object(self.adapter,'make_engine',return_value=engine):
            def quote(**opts):
                return self.generation(dict(model_id=model,prompt='fox',quote_only=True,render=opts))
            for q in ('xhigh','max'):
                result=quote(width=1920,height=1088,quality=q,num_images=2)
                self.assertTrue(result['success'],result)
                p=engine.client.quote.call_args.args[0]
                self.assertEqual(p['quality'],q)
                self.assertEqual(p['image_size'],dict(width=1920,height=1088))
                self.assertEqual(p['num_images'],2)
                self.assertEqual(result['quote']['planning_usd'],.02)
            for pair in [(4000,2000),(1920,1080),(3840,3840),(3200,800)]:
                self.assertFalse(quote(width=pair[0],height=pair[1])['success'])
            self.assertEqual(engine.client.quote.call_count,2)
            engine.client.request.assert_not_called()

    def test_custom_stack_and_pair_repeat(self):
        sid='chat-authoritative'
        rpc=self.ctx.rpcs
        snap=rpc['catalog.get']({})
        self.assertEqual(snap['stacks']['custom'],[])
        with self.assertRaises(ValueError):
            rpc['settings.set'](dict(stack='custom',scope='chat'),session_id=sid)
        groups=dict(snap['stacks'],custom=['fal-ai/flux-2/klein/9b'])
        rpc['catalog.set'](dict(stacks=groups,previous=snap['stacks']))
        rpc['settings.set'](dict(stack='custom',scope='chat'),session_id=sid)
        self.assertEqual(rpc['settings.get']({},session_id=sid)['stack'],'custom')
        before=self.ctx.hooks['pre_llm_call']
        guide=before(user_message='Повтори запрос',session_id=sid,turn_id='t',
            conversation_history=[{'role':'user','content':'Поменяй лица местами'}])
        self.assertIn('paired_edit=true',guide['context'])
        args=dict(prompt='exchange',paired_edit=True,reference_images=['one','two'])
        rejected=self.generation(dict(args,model_id='openai/gpt-image-2.6/flare/edit'))
        self.assertEqual(rejected['error_type'],'outside_chat_model_set')
        rpc['settings.set'](dict(stack='standard',scope='chat'),session_id=sid)
        batch=sys.modules[self.adapter.__name__+'.batch'] if self.adapter.__name__+'.batch' in sys.modules else importlib.import_module(self.adapter.__name__+'.batch')
        with patch.object(self.adapter,'prepare_references',return_value=(['left','right'],None)),patch.object(batch,'run_batch',return_value=dict(success=True)) as run:
            self.assertTrue(self.generation(dict(args,model_id='openai/gpt-image-2.6/flare/edit'))['success'])
            self.assertEqual([x[1] for x in run.call_args.args[1]],[['left','right'],['right','left']])
            self.assertEqual(run.call_args.args[2]['model'],'openai/gpt-image-2.6/flare/text-to-image')

    def test_multiple_per_scene(self):
        self.ctx.rpcs['settings.set'](dict(scope='chat',stack='pro'),session_id='chat-authoritative')
        args=dict(prompt='winter',series_prompts=['bridge','garden'],scene_sources=[['a','b'],['b','c']],
                  scene_ratios=['landscape','portrait'],order_usd=.45)
        batch=importlib.import_module(self.adapter.__name__+'.batch')
        with patch.object(self.adapter,'prepare_references',side_effect=lambda paths,**kw:(paths,None)),patch.object(batch,'run_batch',return_value=dict(success=True)) as run:
            self.assertTrue(self.generation(args)['success'])
            self.assertEqual([x[1] for x in run.call_args.args[1]],args['scene_sources'])
            self.assertEqual(run.call_args.kwargs['ratios'],args['scene_ratios'])
            self.assertEqual(run.call_args.kwargs['order_usd'],.45)
            self.assertFalse(self.generation(dict(args,scene_sources=[['a']]))['success'])
            run.assert_called_once()

    def test_stack_edit_preflight_no_external_calls(self):
        sid='chat-authoritative'
        self.ctx.config['generation_max_estimate_usd']=.2
        self.ctx.rpcs['settings.set'](dict(scope='chat',stack='economy'),session_id=sid)
        core=sys.modules[self.adapter.__name__+'.core']
        self.native_consent.return_value='decline'
        refs=['data:image/png;base64,AA==','data:image/png;base64,AQ==']
        tariff=dict(currency='USD',unit='megapixels',unit_price=.011)
        with patch.object(self.adapter,'prepare_references',return_value=(refs,None)), patch.object(
                core.Client,'validate_request'),patch.object(core,'preflight',return_value=dict(ok=True,prices=[tariff])):
            result=self.generation(dict(prompt='natural light',reference_images=['one','two']))
        self.assertEqual(result['error_type'],'cost_consent_declined',result)
        self.assertFalse(result['inference_submitted'])
        self.assertEqual(result['excess_usd'],.003)
        self.native_consent.assert_called_once()
        message=self.native_consent.call_args.args[0]
        self.assertIn('klein/9b/edit',message)
        self.assertIn('$0.033',message)
        self.assertIn('$0.003',message)
        self.assertNotIn('base64',message)
        self.assertIsNone(self.native_consent.call_args.kwargs['remember_key'])

    def test_edit_stack_limits_and_stale_save(self):
        rpc=self.ctx.rpcs
        snap=rpc['catalog.get']({})
        original=snap['limits']
        self.assertEqual(original,dict(economy=.03,standard=.1,pro=.5,custom=.03))
        values=dict(stacks=snap['stacks'],previous=snap['stacks'],prior_limits=original)
        for v in (False,0,None,11,float('nan'),'0.03'):
            with self.assertRaises(ValueError):
                rpc['catalog.set'](dict(values,limits=dict(original,economy=v)))
        rpc['catalog.set'](dict(values,limits=dict(original,economy=.04)))
        self.assertEqual(rpc['catalog.get']({})['limits']['economy'],.04)
        with self.assertRaises(ValueError):
            rpc['catalog.set'](dict(values,limits=original))
        sid='chat-authoritative'
        self.ctx.config.update(generation_max_estimate_usd=.035)
        state=rpc['settings.set'](dict(scope='chat',stack='economy'),session_id=sid)
        self.assertEqual(state['effective_limit'],.035)

    def test_stack_rates(self):
        service=self.adapter.Discovery(self.adapter.data_directory(),lambda:'')
        call=self.ctx.rpcs['catalog.get']
        with patch.object(self.adapter,'catalog_service',return_value=service):
            service.keygetter=lambda:''
            service.fetch=Mock()
            self.assertTrue(call({'rates_only':True})['missing_key'])
            service.fetch.assert_not_called()
            service.keygetter=lambda:'fixture'
            model='fal-ai/flux-2/klein/9b'
            service.fetch.return_value={'prices':[dict(endpoint_id=k,unit_price=v,unit='megapixels',currency='USD')
                for k,v in [(model,0),(model+'/edit',.04),('unexpected',42),('fal-ai/flux/schnell',-1)]]}
            result=call({'rates_only':True,'endpoint_id':'unexpected'})
            self.assertEqual(result['edits'][model],model+'/edit')
            self.assertEqual(set(result['rates']),{model,model+'/edit'})
            self.assertEqual(result['rates'][model][0]['unit_price'],0)
            self.assertEqual(service.fetch.call_args.args[0],'models/pricing')
            self.assertTrue(all('unexpected' not in c.args[1]['endpoint_id'] for c in service.fetch.call_args_list))
            from_error=sys.modules[self.adapter.Discovery.__module__].DiscoveryError
            def partial(resource,params,key):
                if 'fal-ai/topaz/upscale/image' in params['endpoint_id']:
                    raise from_error('catalog_http_404')
                return service.fetch.return_value
            service.fetch.side_effect=partial
            self.assertEqual(call({'rates_only':True})['rates'],result['rates'])
            service.fetch.reset_mock()
            service.fetch.side_effect=from_error('catalog_http_429')
            self.assertEqual(call({'rates_only':True})['rates'],{})
            service.fetch.assert_called_once()

    def test_profile_stacks_and_character(self):
        sid='chat-authoritative'
        rpc=self.ctx.rpcs
        catalog=rpc['catalog.get']({})
        original=catalog['stacks']
        groups=dict(original,economy=['fal-ai/flux/schnell','fal-ai/flux-2/klein/9b'])
        rpc['catalog.set'](dict(stacks=groups,previous=original))
        self.assertEqual(rpc['catalog.get']({})['stacks'],groups)
        with self.assertRaises(ValueError):
            rpc['catalog.set'](dict(stacks=original,previous=original))
        for bad in ([],['fake'],['fal-ai/qwen-image-layered']):
            with self.assertRaises(ValueError):
                rpc['catalog.set'](dict(stacks=dict(groups,economy=bad),previous=groups))
        rpc['settings.set'](dict(scope='chat',stack='economy'),session_id=sid)
        self.assertEqual(rpc['settings.get']({},session_id=sid)['stack'],'economy')
        self.assertIsNone(rpc['settings.get']({},session_id='other')['stack'])
        for args in (dict(operation='layers'),dict(model_id='fal-ai/z-image/turbo')):
            self.assertFalse(self.generation(dict(prompt='test',**args))['inference_submitted'])
        import importlib
        batch=importlib.import_module(self.adapter.__name__+'.batch')
        with patch.object(self.adapter,'prepare_references',return_value=(['sample'],None)) as read, patch.object(
                batch,'run_batch',return_value=dict(success=True)) as run:
            result=self.generation(dict(prompt='fox',series_prompts=['day','night'],character_reference='photo'))
            self.assertTrue(result['success'],result)
            read.assert_called_once()
            self.assertEqual(run.call_args.args[1],[('fox\nday','sample'),('fox\nnight','sample')])
            self.assertEqual(run.call_args.args[2]['model'],'fal-ai/flux-2/klein/9b')
            self.assertLessEqual(run.call_args.args[2]['max_estimate_usd'],.03)
            active=run.call_args.args[4]
            self.assertTrue(active())
            rpc['catalog.set'](dict(stacks=original,previous=groups))
            self.assertFalse(active())

    def test_one_call_edit_plan_and_limits(self):
        self.ctx.config.update(generation_model='fal-ai/flux/schnell',generation_max_estimate_usd=.01)
        self.adapter.source(self.adapter.data_directory(),'chat-authoritative','fal')
        photo=self.ctx.tools['fal_safe_photo']['handler']
        plan=json.loads(photo(dict(operation='plan',references=1)))
        self.assertEqual(plan['recommended'],'fal-ai/flux-2/klein/9b')
        self.assertFalse(plan['price_checked'])
        for requirements in [dict(references=5),dict(references=1,mask=True),dict(references=True),
                             dict(requested_resolution=8192)]:
            self.assertFalse(json.loads(photo(dict(operation='plan',**requirements)))['success'])
        engine=Mock()
        engine.generate.return_value=dict(success=True)
        with patch.object(self.adapter,'make_engine',return_value=engine), patch.object(
                self.adapter,'prepare_references',return_value=(['ref'],None)):
            refused=self.generation(dict(prompt='blue',model_id='google/nano-banana-3'))
            self.assertFalse(refused['inference_submitted'])
            engine.generate.assert_not_called()
            self.generation(dict(prompt='blue',model_id=plan['recommended'],reference_images=['test']))
        settings=engine.generate.call_args.kwargs['settings']
        self.assertEqual(settings['model'],plan['recommended'])
        self.assertEqual(settings['max_estimate_usd'],.01)
        self.assertEqual(json.loads(photo(dict(operation='plan')))['recommended'],'fal-ai/flux/schnell')

    def test_batch_uses_separate_resolved_attachments(self):
        self.adapter.source(self.adapter.data_directory(),'chat-authoritative','fal')
        import importlib
        batch = importlib.import_module(self.adapter.__name__+'.batch')
        with patch.object(self.adapter, 'prepare_references', side_effect=[(['first'],None),(['second'],None)]) as load, patch.object(batch,'run_batch',return_value={'success':True}) as submit:
            result = self.generation({'prompt':'blue sky','batch_images':['a','b']})
            self.assertTrue(result['success'])
            self.assertEqual([x.args[0] for x in load.call_args_list], [['a'],['b']])
            self.assertEqual(submit.call_args.args[1], [('blue sky','first'),('blue sky','second')])
            self.assertEqual(submit.call_args.args[3],'native-tool-call-id')
            self.assertTrue(submit.call_args.args[4]())
            self.assertEqual(self.generation({'prompt':'mixed','batch_images':['a','b'],'mask_image':'m'})['error_type'],'ambiguous_batch')
            self.assertEqual(submit.call_count,1)

    def test_route_with_real_handler(self):
        params=dict(session_id='chat-authoritative',turn_id='t')
        before=self.ctx.hooks['pre_llm_call']
        guard=self.ctx.hooks['pre_tool_call']
        route=self.ctx.middleware['llm_request']
        req={'tools':[{'name':name} for name in ('image_generate','fal_safe_generate','fal_safe_photo','chat_image_generate','terminal')]}
        provider=Mock()
        provider.name='openai-codex'
        provider.capabilities.return_value={'modalities':['image'],'max_reference_images':2}
        provider.generate.return_value={'success':True}
        registry=types.ModuleType('agent.image_gen_registry')
        registry.get_provider=Mock(return_value=provider)
        msg='Поменяй лица местами на фотографиях'
        call=dict(tool_call_id='native-tool-call-id',**params)
        with patch.dict(sys.modules,{'agent.image_gen_registry':registry}):
            before(user_message=msg,**params)
            self.assertEqual(route(req,provider=provider.name,**params)['request']['tools'],[{'name':'chat_image_generate'}])
            self.assertEqual(guard(tool_name='fal_safe_generate',**call)['action'],'block')
            self.assertIsNone(guard(tool_name='chat_image_generate',**call))
            run=self.ctx.tools['chat_image_generate']['handler']
            args=dict(prompt='swap',reference_images=['one','two'])
            self.assertTrue(json.loads(run(args))['success'])
            self.assertFalse(json.loads(run(args))['success'])
            registry.get_provider.assert_called_once_with('openai-codex')
            self.adapter.source(self.adapter.data_directory(),params['session_id'],'fal')
            before(user_message=msg,**params)
            self.assertFalse(json.loads(run(args))['success'])
            for name in ('image_generate','chat_image_generate','terminal'):
                self.assertEqual(guard(tool_name=name,**call)['action'],'block')
                self.assertEqual(guard(tool_name='tool_call',args={'calls':[{'name':name}]},**call)['action'],'block')
            self.secret.return_value=''
            self.assertIn('FAL_KEY',before(user_message=msg,**params)['context'])
            self.assertEqual(route(req,**params)['request']['tools'],[])
            self.assertEqual(guard(tool_name='fal_safe_generate',**call)['action'],'block')
            self.assertEqual(json.loads(self.ctx.tools['fal_safe_photo']['handler']({'operation':'plan'}))['error_type'],'missing_FAL_KEY')
            provider.generate.assert_called_once()

    def test_video_routes_only_on_request(self):
        before = self.ctx.hooks['pre_llm_call']
        with patch.object(self.adapter, 'chat_identity', return_value='clip'):
            self.assertIn('off', before(user_message='Создай видео',session_id='clip')['context'])
            self.adapter.source(self.adapter.data_directory(), 'clip', 'fal')
            result = before(user_message='Создай короткое видео',session_id='clip')
            self.assertIn('media=video', result['context'])
            self.assertIsNone(before(user_message='Как сделать видео?',session_id='clip'))

    def test_same_turn_id_does_not_mix_chats(self):
        before = self.ctx.hooks['pre_llm_call']
        guard = self.ctx.hooks['pre_tool_call']
        route = self.ctx.middleware['llm_request']
        data = self.adapter.data_directory()
        self.adapter.source(data, 'chat-b', 'fal')
        request = {'tools': [{'name': 'chat_image_generate'}, {'name': 'fal_safe_generate'}]}
        for sid in ('chat-a', 'chat-b'):
            with patch.object(self.adapter, 'chat_identity', return_value=sid):
                before(user_message='Draw a picture', session_id=sid, turn_id='1')
        for sid, target in [('chat-a', 'chat_image_generate'), ('chat-b', 'fal_safe_generate')]:
            params = dict(session_id=sid, turn_id='1')
            self.assertIsNone(guard(tool_name=target, **params))
            self.assertEqual(route(request, **params)['request']['tools'], [{'name': target}])
        with patch.object(self.adapter, 'chat_identity', return_value='chat-b'):
            before(user_message='Hello', session_id='chat-b', turn_id='1')
            self.assertEqual(route(request,session_id='chat-b',turn_id='1')['request']['tools'],[{'name':'fal_safe_generate'}])
            self.assertIsNone(route({'tools':[{'name':'terminal'}]},session_id='chat-b',turn_id='1'))
            self.assertIsNone(guard(tool_name='terminal',session_id='chat-b',turn_id='1'))
        self.assertEqual(guard(tool_name='fal_safe_generate', session_id='chat-a', turn_id='1')['action'], 'block')

    def test_mixed_work_keeps_host_tools_and_image_source(self):
        params=dict(session_id='mixed',turn_id='1')
        with patch.object(self.adapter,'chat_identity',return_value='mixed'):
            self.adapter.source(self.adapter.data_directory(),'mixed','fal')
            before=self.ctx.hooks['pre_llm_call']
            guide=before(user_message='Собери презентацию и нарисуй логотип',**params)
            self.assertIn('inventory',guide['context'])
            request={'tools':[{'name':k} for k in ('read_file','fal_safe_generate','chat_image_generate')]}
            tools=self.ctx.middleware['llm_request'](request,**params)['request']['tools']
            self.assertEqual([t['name'] for t in tools],['read_file','fal_safe_generate'])
            guard=self.ctx.hooks['pre_tool_call']
            self.assertEqual(guard(tool_name='chat_image_generate',**params)['action'],'block')
            self.assertIsNone(guard(tool_name='read_file',**params))

    def test_preview_scoped_alternatives_and_no_post(self):
        sid='chat-authoritative'
        self.ctx.rpcs['settings.set'](dict(scope='chat',stack='standard'),session_id=sid)
        self.adapter.source(self.adapter.data_directory(),sid,'fal')
        with patch.object(self.adapter,'make_engine') as create,patch.object(
                self.adapter,'prepare_references',return_value=(['image'],None)):
            e=create.return_value
            e.journal=self.adapter.Journal(self.adapter.data_directory())
            e.prepare.return_value=dict(model='openai/gpt-image-2.6/flare/edit',payload={})
            e.client.quote.side_effect=self.adapter.SafeError('estimate_partial')
            args=dict(prompt='fox',quote_only=True,reference_images=['photo'])
            result=self.generation(args)
            self.assertEqual(result['error_type'],'estimate_partial')
            self.assertEqual([x['model_id'] for x in result['alternatives']],['fal-ai/nano-banana-2'])
            e.client.quote.side_effect=None
            e.client.quote.return_value={'estimated_usd':0.01}
            self.assertFalse(self.generation(args)['inference_submitted'])
            self.assertFalse(self.generation(dict(args,series_prompts=['a','b']))['success'])
            e.generate.assert_not_called()
            e._submit.assert_not_called()

    def test_group_recovery_partial(self):
        engine=Mock()
        engine.recover.side_effect=[dict(success=True,job_id='a',size_matches_request=False,
            width=512,height=800,requested_size={'width':336,'height':512}),
            dict(success=False,error_type='generation_pending',job_id='b')]
        with patch.object(self.adapter,'make_engine',return_value=engine):
            status=self.ctx.tools['fal_safe_status']['handler']
            self.assertFalse(json.loads(status({'job_ids':['a','a']}))['success'])
            result=json.loads(status({'job_ids':['a','b']}))
            self.assertEqual(result['batch_status'],'partial')
            self.assertEqual(result['pending_jobs'],['b'])
            self.assertEqual(result['size_mismatches'][0]['height'],800)
            self.assertEqual(engine.recover.call_count,2)
            engine.generate.assert_not_called()

    def test_legacy_defaults_and_manual_edits(self):
        prefs=self.adapter.Preferences(self.adapter.data_directory(),self.ctx,
            self.adapter.Journal(self.adapter.data_directory()),self.adapter.key_available)
        fresh=prefs.sets()
        legacy={k:[i for i in v if i not in ('fal-ai/clarity-upscaler','fal-ai/flux-lora/inpainting')
                  and not (k in ('standard','economy') and i=='fal-ai/qwen-image-layered')
                  and i!='fal-ai/nano-banana-2']
                for k,v in fresh.items() if k!='custom'}
        def store(value):
            with prefs.connect() as db:
                db.execute('INSERT OR REPLACE INTO stacks VALUES (1,?)',(json.dumps(value),))
        earlier=dict(fresh, custom=['fal-ai/flux/schnell'],economy=fresh['economy'][:-1],
                     standard=[v for v in fresh['standard'] if v!='fal-ai/nano-banana-2'])
        store(earlier)
        self.assertEqual(prefs.sets(),dict(fresh,custom=earlier['custom']))
        store(legacy)
        self.assertEqual(prefs.sets(),fresh)
        store(dict(legacy,custom=[]))
        self.assertEqual(prefs.sets(),dict(legacy,custom=[]))
        legacy['economy'].reverse()
        store(legacy)
        self.assertEqual(prefs.sets(),dict(legacy,custom=[]))

    def test_stack_settings_never_wait_for_discovery(self):
        self.discovery.snapshot.side_effect=AssertionError('unexpected discovery')
        data=self.ctx.rpcs['catalog.get']({'stacks_only':True})
        self.assertIn('choices',data)
        self.assertIn('usage',data)
        self.assertEqual(data['enabled_ids'],[])
        result=self.ctx.rpcs['catalog.set'](dict(stacks_only=True,stacks=data['stacks'],previous=data['stacks']))
        self.assertEqual(result['stacks'],data['stacks'])
        self.discovery.snapshot.assert_not_called()

    def test_tier_tools_and_explicit_once(self):
        sid='chat-authoritative'
        rpc=self.ctx.rpcs
        rpc['settings.set'](dict(scope='chat',stack='economy'),session_id=sid)
        self.adapter.source(self.adapter.data_directory(),sid,'fal')
        photo=self.ctx.tools['fal_safe_photo']['handler']
        get=lambda:json.loads(photo({'operation':'inventory'}))
        original=get()
        ops=original['specialists']
        self.assertTrue(ops['clarity']['active'])
        self.assertTrue(ops['inpaint']['mask_required'])
        self.assertTrue(ops['layers']['active'])
        groups=original['sets']
        rpc['catalog.set'](dict(stacks=dict(groups,economy=[x for x in groups['economy']
            if x!=ops['layers']['endpoint']]),previous=groups))
        original=get()
        ops=original['specialists']
        self.assertTrue(ops['layers']['one_time_available'])
        self.assertFalse(ops['layers']['active'])
        args=dict(prompt='split',operation='layers',reference_images=['photo'])
        self.assertTrue(self.generation(args)['one_time_available'])
        with patch.object(self.adapter,'make_engine') as create,patch.object(
                self.adapter,'prepare_references',return_value=(['image'],None)):
            submit=create.return_value._submit
            submit.return_value={'success':False,'error_type':'cost_consent_declined'}
            self.assertEqual(self.generation(dict(args,one_time=True))['error_type'],'cost_consent_declined')
            self.assertTrue(submit.call_args.args[0]['outside_stack'])
            self.assertEqual(original,get())
            self.assertEqual(self.generation(dict(args,operation='inpaint'))['error_type'],'invalid_special_mask')
            self.assertEqual(submit.call_count,1)
        self.assertEqual(self.generation(dict(args,one_time='true'))['error_type'],'invalid_one_time_request')

    def test_unit_rates_without_generation(self):
        photo=self.ctx.tools['fal_safe_photo']['handler']
        self.assertFalse(json.loads(photo({'operation':'rates'}))['success'])
        self.adapter.source(self.adapter.data_directory(),'chat-authoritative','fal')
        self.discovery.rates.return_value=({'fal-ai/clarity-upscaler':[dict(unit_price=.01,unit='images',currency='USD')]},None)
        info=json.loads(photo({'operation':'rates'}))
        self.assertFalse(info['inference_submitted'])
        self.assertIn('fal-ai/clarity-upscaler',info['rates'])

    def test_local_inventory_and_empty_selection(self):
        photo=self.ctx.tools['fal_safe_photo']['handler']
        prefs=self.adapter.Preferences
        with patch.object(prefs,'stack',return_value=({'model':'fal-ai/flux/schnell','max_estimate_usd':.03},'custom',[])):
            info=json.loads(photo({'operation':'inventory'}))
            self.assertFalse(info['inference_submitted'])
            self.assertFalse(info['price_checked'])
            self.assertEqual(set(info['sets']),{'economy','standard','pro','custom'})
            self.assertFalse(any(m['active'] for m in info['models'].values()))
            self.assertFalse(any(m['active'] for m in info['specialists'].values()))
            self.assertEqual(json.loads(photo({'operation':'capabilities'}))['error_type'],'empty_chat_model_set')
            self.assertEqual(self.generation({'prompt':'test','operation':'layers'})['error_type'],'fal_disabled_for_chat')
            self.adapter.source(self.adapter.data_directory(),'chat-authoritative','fal')
            self.assertEqual(self.generation({'prompt':'test','operation':'layers'})['error_type'],'empty_chat_model_set')
        with patch.object(prefs,'stack',return_value=({'model':'fal-ai/flux/schnell','max_estimate_usd':.03},'custom',['fal-ai/flux/schnell','fal-ai/qwen-image-layered'])):
            info=json.loads(photo({'operation':'inventory'}))
            self.assertEqual([k for k,m in info['models'].items() if m['active']],['fal-ai/flux/schnell'])
            self.assertEqual([k for k,m in info['specialists'].items() if m['active']],['layers'])
            self.assertEqual(info['specialists']['layers']['reference_range'],[1,1])

    def test_native_registration_and_bounded_request_schema(self):
        info=json.loads(self.ctx.tools['fal_safe_photo']['handler']({'operation':'capabilities'}))
        self.assertIn('layers',info['specialists'])
        self.assertNotIn('publication',info['workflow'])
        operations=self.ctx.tools['fal_safe_photo']['schema']['parameters']['properties']['operation']['enum']
        self.assertEqual(set(operations),{'inventory','rates','capabilities','plan','review','psd'})
        self.assertGreater(info['outputs_per_request'],0)
        self.assertEqual(set(self.ctx.tools), {'fal_safe_generate', 'fal_safe_status','fal_safe_photo','chat_image_generate'})
        self.assertEqual(set(self.ctx.hooks), {'pre_llm_call','pre_tool_call'})
        self.assertEqual(set(self.ctx.middleware), {'llm_request'})
        self.assertEqual(set(self.ctx.rpcs), {
            'settings.get', 'settings.set', 'settings.reset', 'settings.revoke','settings.preview','catalog.get','catalog.set','billing.get','studio'})
        self.assertEqual(len(self.ctx.providers), 1)
        self.assertEqual(self.ctx.providers[0].name, 'fal-safe')
        self.assertEqual(len(self.ctx.skills), 1)
        skill_args, _ = self.ctx.skills[0]
        self.assertEqual(skill_args[0], 'fal-images')
        self.assertEqual(skill_args[1].relative_to(Path(self.adapter.__file__).parent).as_posix(),
                         'skills/fal-images/SKILL.md')
        entry = self.ctx.tools['fal_safe_generate']
        self.assertEqual(entry['toolset'], 'fal_safe')
        self.assertEqual(entry['requires_env'], ['FAL_KEY'])
        schema = entry['schema']['parameters']
        self.assertEqual(set(schema['properties']), {'render','quote_only','prompt', 'requested_resolution','reference_images','mask_image','media','batch_images','series_prompts','markup_image','native','operation','one_time','model_id','character_reference','paired_edit','scene_sources','scene_ratios','order_usd'})
        self.assertEqual(schema['required'], ['prompt'])
        self.assertIs(schema['additionalProperties'], False)
        self.assertEqual(schema['properties']['prompt']['maxLength'], 4000)
        status = self.ctx.tools['fal_safe_status']['schema']['parameters']
        self.assertEqual(set(status['properties']), {'job_id','job_ids'})
        self.assertIs(status['additionalProperties'], False)

    def test_rpc_uses_authoritative_keyword_session_not_spoofed_params(self):
        preferences = Mock()
        preferences.stack.return_value=({},None,None)
        preferences.menu.return_value={'names':{},'groups':{}}
        for method in ('snapshot', 'set', 'reset', 'revoke'):
            getattr(preferences, method).return_value = {'session_id': 'authorized-chat'}
        params = {'session_id': 'spoofed-chat', 'scope': 'defaults', 'values': {'quality': 'high'}}
        with patch.object(self.adapter, 'Preferences', return_value=preferences), \
             patch.object(self.adapter, 'Journal'):
            for name in ('get', 'set', 'reset', 'revoke'):
                result = self.ctx.rpcs['settings.' + name](params, session_id='authorized-chat')
                self.assertEqual(result['session_id'], 'authorized-chat')
        preferences.snapshot.assert_called_once_with('authorized-chat')
        preferences.set.assert_called_once_with('authorized-chat', {'quality': 'high'}, 'defaults')
        preferences.reset.assert_called_once_with('authorized-chat')
        preferences.revoke.assert_called_once_with('authorized-chat')

    def test_settings_snapshot_exposes_key_presence_without_secret(self):
        result = self.ctx.rpcs['settings.get']({}, session_id='chat-snapshot')
        self.assertIs(result['key_configured'], True)
        self.assertNotIn(FIXTURE_KEY, json.dumps(result))
        self.assertFalse({'api_key', 'FAL_KEY', 'credentials', 'token'} & set(result))
        self.secret.return_value = None
        without_key = self.ctx.rpcs['settings.get']({}, session_id='chat-snapshot')
        self.assertIs(without_key['key_configured'], False)
        self.secret.assert_called_with('FAL_KEY')

    def test_native_defaults_use_generation_prefix_instead_of_reserved_model_key(self):
        snapshot = self.ctx.rpcs['settings.get']({}, session_id='chat-defaults')
        expected = {'generation_' + key for key in snapshot['defaults']}
        self.assertEqual(set(self.ctx.reads), expected)
        result = self.ctx.rpcs['settings.set'](
            {'scope': 'defaults', 'values': {'quality': 'high'}}, session_id='chat-defaults')
        self.assertEqual(self.ctx.writes, [('generation_quality', 'high')])
        self.assertEqual(result['defaults']['quality'], 'high')
        self.assertTrue(all(key.startswith('generation_') for key in self.ctx.reads))

    def test_cached_chat_consent_does_not_allow_single_query_or_background(self):
        journal = self.adapter.Journal(self.adapter.data_directory())
        _, revision = journal.consent_state('chat-authoritative')
        self.assertTrue(journal.grant_consent('chat-authoritative', 'cached-cost-profile', revision))
        self.assertEqual(self.ctx.rpcs['settings.get']({}, session_id='chat-authoritative')['consent'],
                         'granted')
        for single_query, background in ((True, False), (False, True)):
            with self.subTest(single_query=single_query, background=background):
                self.no_human.return_value = single_query
                self.autonomous_turn.return_value = background
                with patch.object(self.adapter, 'make_engine') as make_engine:
                    result = self.generation({'prompt': 'fixture teapot'})
                    self.assertEqual(result['error_type'], 'interactive_chat_required')
                    self.assertIs(result['inference_submitted'], False)
                    provider_result = self.adapter.FalSafeProvider().generate('fixture teapot')
                    self.assertEqual(provider_result['error_type'], 'interactive_chat_required')
                    make_engine.assert_not_called()

    def test_unavailable_native_context_or_key_fails_before_engine(self):
        with patch.object(self.adapter, 'make_engine') as make_engine:
            self.no_human.side_effect = RuntimeError('fixture native context unavailable')
            self.assertEqual(self.generation({'prompt': 'fixture'})['error_type'], 'interactive_chat_required')
            self.no_human.side_effect = None
            self.secret.side_effect = RuntimeError('fixture credential scope unavailable')
            result = self.generation({'prompt': 'fixture'})
            self.assertEqual(result['error_type'], 'missing_FAL_KEY')
            self.assertIs(result['inference_submitted'], False)
            make_engine.assert_not_called()

    def test_opt_in_is_required_per_chat(self):
        with patch.object(self.adapter,'make_engine') as engine:
            self.assertEqual(self.generation({'prompt':'test'})['error_type'],'fal_disabled_for_chat')
            self.ctx.rpcs['settings.set']({'scope':'chat','image_source':'fal'},session_id='another-chat')
            self.assertEqual(self.generation({'prompt':'test'})['error_type'],'fal_disabled_for_chat')
            engine.assert_not_called()

    def test_tool_binds_saved_settings_and_native_call_id_not_agent_overrides(self):
        self.adapter.source(self.adapter.data_directory(),'chat-authoritative','fal')
        preferences = Mock()
        saved = {'model': 'saved-model', 'quality': 'balanced', 'num_images': 2}
        preferences.stack.return_value = (saved,None,None)
        engine = Mock()
        engine.generate.return_value = {'success': True, 'image': 'fixture-image'}
        with patch.object(self.adapter, 'Preferences', return_value=preferences), \
             patch.object(self.adapter, 'Journal'), \
             patch.object(self.adapter, 'make_engine', return_value=engine) as make_engine:
            result = self.generation({'prompt': 'fixture teapot', 'model': 'spoof-model',
                                      'session_id': 'spoof-chat', 'request_token': 'spoof-call',
                                      'settings': {'num_images': 4}})
        preferences.stack.assert_called_once_with('chat-authoritative')
        make_engine.assert_called_once_with('chat-authoritative')
        engine.generate.assert_called_once_with('fixture teapot', settings=saved,
                                                request_token='native-tool-call-id', requested_resolution=None)
        self.assertTrue(result['success'])
        self.assertIn('display_hint', result)
        self.assertNotIn(FIXTURE_KEY, json.dumps(result))

    def test_explicit_user_resolution_reaches_bounded_engine(self):
        self.adapter.source(self.adapter.data_directory(),'chat-authoritative','fal')
        engine = Mock()
        engine.generate.return_value = {'success': False, 'error_type': 'unsupported_requested_resolution'}
        with patch.object(self.adapter, 'make_engine', return_value=engine):
            self.generation({'prompt': 'teapot', 'requested_resolution': 8192})
        self.assertEqual(engine.generate.call_args.kwargs['requested_resolution'], 8192)

    def test_draft_price_preview_uses_unsaved_values_without_mutating_chat(self):
        self.adapter.source(self.adapter.data_directory(),'chat-preview','fal')
        before=self.ctx.rpcs['settings.get']({},session_id='chat-preview')['settings']
        values={**before,'model':'fal-ai/flux-2/klein/9b','resolution':1024,'num_images':4}
        with patch.object(self.adapter,'price_preview',return_value={'estimated_usd':.048,'currency':'USD'}) as price:
            result=self.ctx.rpcs['settings.preview']({'values':values},session_id='chat-preview')
        self.assertEqual(result['session_id'],'chat-preview')
        self.assertEqual(result['price_preview']['estimated_usd'],.048)
        price.assert_called_once_with(values)
        self.assertEqual(self.ctx.rpcs['settings.get']({},session_id='chat-preview')['settings'],before)
        self.assertEqual(self.ctx.writes,[])

    def test_billing_uses_separate_optional_key_without_inference_key_fallback(self):
        self.secret.side_effect=lambda name:None if name=='FAL_BILLING_KEY' else FIXTURE_KEY
        result=self.ctx.rpcs['billing.get']({},session_id='chat-billing')
        self.assertEqual(result['status'],'not_configured')
        self.assertIsNone(result['cost_total'])
        self.assertIs(result['billing_key_configured'],False)
        self.assertNotIn(FIXTURE_KEY,json.dumps(result))

    def test_billing_request_ids_and_dates_are_scoped_to_authoritative_chat(self):
        import time
        import importlib
        billing=importlib.import_module(self.adapter.__name__+'.billing')
        journal=self.adapter.Journal(self.adapter.data_directory())
        with journal.connect() as db:
            for name,session in [('mine','chat-billing'),('other','chat-other')]:
                db.execute('INSERT INTO jobs VALUES (?,?)',(name,json.dumps({'request_id':name,'session':session,'created_at':time.time()-10})))
        client=Mock();client.read.return_value={'status':'ok','cost_total':'.05'}
        with patch.object(billing,'BillingClient',return_value=client) as factory:
            result=self.ctx.rpcs['billing.get']({},session_id='chat-billing')
        self.assertEqual(client.read.call_args.args[0],['mine'])
        self.assertIsInstance(client.read.call_args.args[1],str)
        self.assertIsInstance(client.read.call_args.args[2],str)
        self.assertEqual(result['status'],'ok')
        self.assertNotIn(FIXTURE_KEY,json.dumps(result))

    def test_make_engine_uses_scoped_secret_and_nonremembered_native_consent(self):
        with patch.object(self.adapter, 'Client') as client, \
             patch.object(self.adapter, 'Engine') as engine:
            self.adapter.make_engine('explicit-chat')
        client.assert_called_once_with(FIXTURE_KEY)
        args = engine.call_args.args
        self.assertEqual(args[3], 'explicit-chat')
        self.assertEqual(args[2]('fixture price notice'), 'accept')
        call = self.native_consent.call_args
        self.assertEqual(call.args[0], 'fixture price notice')
        self.assertIsNone(call.kwargs['remember_key'])
        self.assertEqual(call.kwargs['surface'], 'fal-safe-cost')

    def test_status_uses_recovery_only_and_never_generate(self):
        engine = Mock()
        engine.recover.return_value = {'success': False, 'error_type': 'generation_pending'}
        with patch.object(self.adapter, 'make_engine', return_value=engine):
            result = json.loads(self.ctx.tools['fal_safe_status']['handler']({'job_id': 'fixture-job'}))
        self.assertEqual(result['error_type'], 'generation_pending')
        engine.recover.assert_called_once_with('fixture-job', wait_seconds=0)
        engine.generate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
