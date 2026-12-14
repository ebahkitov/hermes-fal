import importlib
import unittest
from test_core import core

pub = importlib.import_module(core.__package__ + '.publication')
source = importlib.import_module(core.__package__ + '.image_source')


class PublicationTests(unittest.TestCase):
    def test_story(self):
        self.assertTrue(source.image_request('Напиши сказку с иллюстрациями'))
        self.assertIn('pages', source.guide('fal')['context'])
        self.assertIsNone(pub.copy_for(None, 1))
        self.assertEqual(pub.copy_for([dict(text='Сова'), dict(title='Лиса')], 2), [('', 'Сова'), ('Лиса', '')])

    def test_invalid_before_generation(self):
        for pages in ([], [{}], [dict(text='a'*1401)], [dict(text=1)], [dict(url='x')]):
            with self.assertRaises(ValueError):
                pub.copy_for(pages, 1)
