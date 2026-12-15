import importlib
import unittest
from test_core import core

pub = importlib.import_module(core.__package__ + '.publication')
source = importlib.import_module(core.__package__ + '.image_source')


class PublicationTests(unittest.TestCase):
    def test_review_order_and_ownership(self):
        from unittest.mock import Mock
        pdf=importlib.import_module(core.__package__+'.illustrations')
        journal=Mock()
        journal.get.side_effect=lambda job: dict(session='owner',state='COMPLETED',
            result=dict(images=[dict(url='https://v3.fal.media/'+job+'.png')]))
        review=pdf.review(journal,'owner',['second','first'])
        self.assertFalse(review['visually_checked'])
        self.assertEqual([(i['page'],i['job_id']) for i in review['scenes']],[(1,'second'),(2,'first')])
        self.assertFalse(pdf.review(journal,'other',['first'])['success'])

    def test_story(self):
        self.assertTrue(source.image_request('Напиши сказку с иллюстрациями'))
        self.assertNotIn('pages', source.guide('fal')['context'])
        self.assertIn('inventory',source.guide('fal')['context'])
        self.assertFalse(source.image_request('У книги с иллюстрациями измени формат страниц'))
        self.assertIsNone(pub.copy_for(None, 1))
        self.assertEqual(pub.copy_for([dict(text='Сова'), dict(title='Лиса')], 2), [('', 'Сова'), ('Лиса', '')])

    def test_invalid_before_generation(self):
        for pages in ([], [{}], [dict(text='a'*1401)], [dict(text=1)], [dict(url='x')]):
            with self.assertRaises(ValueError):
                pub.copy_for(pages, 1)
