import tempfile
import unittest
from unittest.mock import patch
from test_core import FakeClient, core


class MissingDimensionsClient(FakeClient):
    def request(self,method,url,payload=None):
        value=super().request(method,url,payload)
        for image in value.get('images',[]):
            image.pop('width',None);image.pop('height',None)
        return value


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.journal=core.Journal(temp.name)
        self.client=MissingDimensionsClient()
        self.engine=core.Engine(self.client,self.journal,lambda notice:'accept','chat-a')
        self.settings={'model':'fal-ai/flux-2/klein/9b','resolution':1024}

    def test_missing_metadata_can_recover_same_request_after_restart_without_post(self):
        with patch.object(core,'image_dimensions',side_effect=ValueError('temporary CDN error')):
            first=self.engine.generate('blue teapot',settings=self.settings)
        self.assertEqual(first['error_type'],'missing_image_dimensions')
        restarted=core.Engine(self.client,core.Journal(self.journal.path.parent),lambda notice:'decline','chat-a')
        with patch.object(core,'image_dimensions',return_value=(1024,1024)):
            recovered=restarted.recover(first['job_id'])
        self.assertTrue(recovered['success'])
        self.assertEqual(recovered['request_id'],first['request_id'])
        self.assertEqual((recovered['width'],recovered['height']),(1024,1024))
        self.assertEqual(sum(call[0]=='POST' for call in self.client.calls),1)

    def test_another_chat_cannot_read_known_job_or_its_image(self):
        with patch.object(core,'image_dimensions',return_value=(1024,1024)):
            first=self.engine.generate('blue teapot',settings=self.settings)
        count=len(self.client.calls)
        other=core.Engine(self.client,self.journal,lambda notice:'accept','chat-b')
        denied=other.recover(first['job_id'])
        self.assertEqual(denied['error_type'],'job_not_found_in_this_chat')
        self.assertIsNone(denied.get('image'))
        self.assertEqual(len(self.client.calls),count)

    def test_safety_rejection_never_becomes_a_metadata_retry(self):
        self.client.flags=[True]
        first=self.engine.generate('blue teapot',settings=self.settings)
        self.assertEqual(first['error_type'],'content_blocked_by_safety_checker')
        count=len(self.client.calls)
        with patch.object(core,'image_dimensions',side_effect=AssertionError('must not fetch unsafe output')):
            second=self.engine.recover(first['job_id'])
        self.assertEqual(second['error_type'],'content_blocked_by_safety_checker')
        self.assertEqual(len(self.client.calls),count)


if __name__=='__main__':unittest.main()
