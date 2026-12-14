from test_core import core
from fal_safe_test.image_source import source,guide,native,image_request
from pathlib import Path
from unittest.mock import Mock
import unittest,tempfile
class TestSource(unittest.TestCase):
 def test_scopes(self):
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)
        self.assertEqual(source(path,'a'),'chat')
        source(path,'a','fal')
        self.assertEqual(source(path,'a'),'fal')
        source(path,'agent:main:local:dm:a','chat')
        self.assertEqual(source(path,'a'),'chat')
        self.assertEqual(source(path,'b'),'chat')
        with self.assertRaises(ValueError):source(path,'a','wrong')
 def test_card(self):
    self.assertTrue(image_request('Сгенерируй карточку для товара на озон, NFC брелок с чипом NTAG215'))
    self.assertFalse(image_request('Проанализируй фотографию'))
    self.assertFalse(image_request('Напиши промпт для картинки'))
    self.assertIn('chat_image_generate',guide('chat')['context'])
 def test_chat_no_fallback(self):
    get=Mock(return_value=None)
    self.assertFalse(native({'prompt':'one'},get)['success'])
    get.assert_not_called()
    self.assertFalse(native({'prompt':'one'},get,preferred='openai-codex')['success'])
    get.assert_called_once_with('openai-codex')
 def test_chat(self):
    p=Mock()
    p.name='openai-codex'
    p.capabilities.return_value={'modalities':['image','text'],'max_reference_images':2}
    p.generate.return_value={'success':True}
    self.assertTrue(native({'prompt':'include Б','reference_images':['one']},lambda n:p,preferred=p.name)['success'])
    p.generate.assert_called_once_with(prompt='include Б',aspect_ratio='square',reference_image_urls=['one'])
 def test_auto(self):
    def provider(name,limit=1):
        p=Mock()
        p.name=name
        p.is_available.return_value=True
        p.capabilities.return_value={'modalities':['image','text'],'max_reference_images':limit}
        p.generate.return_value={'success':True}
        return p
    codex=provider('openai-codex')
    alt=provider('other',4)
    fal=provider('fal',8)
    safe=provider('fal-safe',8)
    get=Mock(side_effect={p.name:p for p in (codex,alt,fal,safe)}.get)
    args={'prompt':'test','reference_images':['a','b']}
    for name in ('fal-safe','fal',None):
        self.assertFalse(native(args,get,preferred=name)['success'])
    get.assert_not_called()
    self.assertFalse(native(args,get,preferred='openai-codex')['success'])
    get.assert_called_once_with('openai-codex')
    alt.generate.assert_not_called()
    codex.generate.assert_not_called()
    fal.generate.assert_not_called()
    safe.generate.assert_not_called()
    alt.generate.return_value={'success':False}
    self.assertFalse(native(args,get,preferred='other')['success'])
    alt.generate.assert_called_once()
    codex.generate.assert_not_called()
    self.assertFalse(native(args,lambda n:fal,preferred='other')['success'])

 def test_edit_requests(self):
    for text in ('ПОменяй лица местами на фотографиях','Убери фон','Отредактируй фото','Swap faces','А теперь с помощью FAL'):
        self.assertTrue(image_request(text),text)
    self.assertFalse(image_request('Проанализируй фото'))
