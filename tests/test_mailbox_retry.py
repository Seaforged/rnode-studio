"""Exact stored LXMF envelopes through the reference node, without network I/O."""
from contextlib import ExitStack
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "messenger")]
import test_mailbox_submit as fixture
import test_mailbox_deposit as android_fixture
import mailbox_journal as journal
import mailbox_submit as submit
import mailbox_deposit as bridge
import LXMF


class ExactRetry(unittest.TestCase):
    def setUp(self):
        self.f = fixture.MailboxSubmit()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def leave_uncertain(self, text="Original mailbox text"):
        self.text = text
        self.f.packet = "lost_proof"
        with patch.object(submit, "_now", side_effect=lambda: 161. if self.f.sent else 100.):
            outcome = self.f.deposit(text)
        self.assertEqual(outcome.status, "no_receipt")
        self.assertTrue(outcome.handed_over)
        self.token = self.f.marker()
        self.assertIsNotNone(self.token)
        self.record = submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token)
        self.assertEqual(self.record.text,text)
        return outcome

    def approve(self, **kw):
        return submit.approve_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token,
                                    self.f.gate,**kw)

    def retry(self, grant=None):
        return submit.submit(grant or self.approve(),**self.f.scope(self.text))

    def test_retry_uses_exact_bytes_and_one_message_after_local_reopen(self):
        original = self.leave_uncertain()
        fresh = journal.Journal(self.f.root,handle=self.f.inbox.handle)
        self.assertEqual(fresh.pending(self.f.local.hash,self.f.peer.hash,self.f.node.hash),self.token)
        raw = fresh.file.read_bytes()
        for secret in (self.text.encode(), self.f.local.hash,self.f.peer.hash,self.f.node.hash,
                       self.record.envelope, self.record.message_id):
            self.assertNotIn(secret,raw)
        self.f.packet="arrives"
        grant = self.approve()
        with patch.object(LXMF.LXMessage,"__init__",side_effect=AssertionError("new message on retry")) as constructor, \
             patch.object(LXMF.LXStamper,"generate_stamp",side_effect=AssertionError("new stamp on retry")):
            result=self.retry(grant)
            constructor.assert_not_called()
        self.assertEqual((result.status,result.message_id,result.transient_id),
                         ("accepted",original.message_id,original.transient_id))
        self.assertEqual(len(self.f.sent),2)
        self.assertEqual(self.f.sent[0],self.f.sent[1])
        self.assertEqual(len(self.f.entries),1)
        self.assertEqual(self.f.keeper.client_propagation_messages_received,2)
        self.assertEqual(len(self.f.stored()),1)
        self.assertEqual(self.f.marker(),self.token)
        self.assertEqual(submit.submit(grant,**self.f.scope(self.text)).status,"invalid_grant")
        self.assertEqual(len(self.f.sent),2)

    def test_only_a_confirmed_retry_keeps_its_contacts(self):
        self.leave_uncertain()
        contacts=self.f.contacts()
        grant=self.approve()  # Includes the local review of the stored original.
        self.assertEqual(contacts.used(),set())
        self.f.packet="arrives"
        self.assertEqual(self.retry(grant).status,"accepted")
        self.assertEqual(contacts.used(),{self.f.peer.hash,self.f.node.hash})
        self.assertEqual(self.f.sent[0],self.f.sent[1])

    def test_cancel_expiry_wrong_scope_or_resolved_token_never_resends(self):
        self.leave_uncertain()
        for mode in ("cancel","expire","wrong_text","scope","resolved"):
            grant=self.approve()
            args=self.f.scope(self.text)
            if mode=="cancel": self.f.live=False
            elif mode=="expire": grant._deadline=0
            elif mode=="wrong_text": args["text"]="A different message"
            elif mode=="scope": args["recipient"]=self.f.other.hash
            elif mode=="resolved":
                self.assertTrue(submit.resolve(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token))
            result=submit.submit(grant,**args)
            self.assertFalse(result.handed_over)
            self.assertEqual(len(self.f.sent),1)
            if mode!="resolved": self.assertEqual(self.f.marker(),self.token)
            self.f.live=True

    def test_timeout_on_retry_retains_same_token_and_original_envelope(self):
        self.leave_uncertain()
        grant=self.approve()
        with patch.object(submit,"_now",side_effect=lambda: grant._deadline+1 if len(self.f.sent)>1 else grant._deadline-30):
            result=self.retry(grant)
        self.assertTrue(result.handed_over)
        self.assertEqual(result.status,"no_receipt")
        self.assertEqual(self.f.marker(),self.token)
        again=submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token)
        self.assertEqual(again,self.record)
        self.assertEqual(self.f.sent[0],self.f.sent[1])
        self.assertEqual(len(self.f.entries),1)

    def test_legacy_or_corrupt_payload_cannot_become_a_retry(self):
        j=journal.Journal(self.f.root,handle=self.f.inbox.handle)
        token=j.reserve(self.f.local.hash,self.f.peer.hash,self.f.node.hash,b"x"*32)
        self.assertIsNone(submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,token))
        self.assertIsNone(submit.approve_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,token,self.f.gate))
        self.assertTrue(submit.resolve(self.f.local.hash,self.f.peer.hash,self.f.node.hash,token))
        self.leave_uncertain()
        with j._locked() as check:
            records,directory=j._load()
            key=next(iter(records))
            damaged=bytearray(records[key]); damaged[-1]^=1; records[key]=bytes(damaged)
            j._save(records,directory,check)
        with self.assertRaises(journal.JournalError):
            submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token)
        self.assertEqual(self.f.marker(),self.token)
        self.assertEqual(len(self.f.sent),1)

    def test_resource_retry_preserves_exact_envelope_and_uncertain_record(self):
        self.text=fixture.LONG
        original=self.f.deposit(self.text)
        self.assertEqual(original.status,"transferred")
        self.token=self.f.marker()
        self.assertIsNotNone(self.token)
        stored=submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token)
        self.assertEqual(stored.representation,LXMF.LXMessage.RESOURCE)
        result=self.retry()
        self.assertEqual((result.status,result.message_id,result.transient_id),
                         ("transferred",original.message_id,original.transient_id))
        self.assertEqual(self.f.sent[0],self.f.sent[1])
        self.assertEqual(self.f.marker(),self.token)
        self.assertEqual(len(self.f.entries),1)
        self.assertEqual(len(self.f.stored()),1)

    def test_rejected_retry_cannot_erase_the_original_uncertainty(self):
        self.leave_uncertain()
        # Node now demands more work. It refuses this retry, which says
        # nothing about the copy accepted during the first unproven handoff.
        self.f.keeper.propagation_stamp_cost=16
        result=self.retry()
        self.assertEqual(result.status,"rejected")
        self.assertTrue(result.handed_over)
        self.assertEqual(self.f.marker(),self.token)
        self.assertEqual(submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token),self.record)
        self.assertEqual(len(self.f.entries),1)

    def test_accepted_retry_keeps_the_record_when_the_node_lost_its_copy(self):
        self.leave_uncertain()
        for entry in list(self.f.entries.values()): Path(entry[1]).unlink()
        self.f.entries.clear()
        self.f.packet="arrives"
        self.assertEqual(self.retry().status,"accepted")
        self.assertEqual((len(self.f.entries),len(self.f.stored())),(0,0))
        self.assertEqual(submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token),self.record)

    def test_accepted_retry_keeps_the_record_when_the_first_write_failed(self):
        folder=self.f.keeper.messagepath
        self.f.keeper.messagepath=str(self.f.root/"absent")
        self.leave_uncertain()
        self.f.keeper.messagepath=folder
        self.assertEqual(len(self.f.entries),0)
        self.f.packet="arrives"
        self.assertEqual(self.retry().status,"accepted")
        self.assertEqual(len(self.f.entries),0)
        self.assertEqual(submit.review_retry(self.f.local.hash,self.f.peer.hash,self.f.node.hash,self.token),self.record)


class AndroidRetry(unittest.TestCase):
    def setUp(self):
        self.ui=android_fixture.AndroidDeposit()
        self.addCleanup(self.ui.doCleanups)
        self.ui.setUp()
        self.f=self.ui.f

    def dispatch(self,action,token="",tap=None):
        return json.loads(bridge.dispatch(action,*self.ui.ids,"",token,tap or android_fixture.Tap(),90.))

    def test_local_review_and_one_explicit_retry_use_original_text_and_bytes(self):
        self.f.packet="expired"
        self.assertEqual(self.ui.call()["status"],"no_receipt")
        token=self.f.marker()
        self.assertEqual(self.dispatch("inspect"),dict(status="review",marker=token,retryable=True))
        review=self.dispatch("review_retry",token)
        self.assertEqual(review["text"],self.ui.text)
        self.assertEqual(review["marker"],token)
        self.assertEqual(len(self.f.sent),1)
        self.f.packet="arrives"
        tap=android_fixture.Tap()
        self.assertEqual(self.dispatch("retry",token,tap),dict(status="accepted",handed_over=True))
        self.assertEqual(self.f.sent[0],self.f.sent[1])
        self.assertEqual(self.dispatch("retry",token,tap)["status"],"invalid_grant")
        self.assertEqual(len(self.f.sent),2)
        self.assertEqual(self.f.marker(),token)
        self.assertEqual([row[0] for row in self.f.stored()],[self.ui.text])


if __name__=="__main__":
    unittest.main()

