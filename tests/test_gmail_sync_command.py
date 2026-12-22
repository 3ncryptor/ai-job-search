"""Guards for /gmail-sync's Gmail query semantics.

The command's stated intent is "skip sent/drafts - status signals come
from what employers send you". `in:inbox` does not mean that: it matches
only messages currently IN the inbox, so it also excludes every archived
message - and, self-defeatingly, the mail matched by the very
job-search label Step 3.1 hunts for, because the standard filter that
applies such a label also archives ("skip the inbox"). The correct
operators for the stated intent are `-in:sent -in:drafts` (review
finding F18, 2026-08-19). The failure mode is silent under-detection: a
missed rejection or interview invite just looks like "no updates".
"""
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
GMAIL_SYNC = REPO / ".claude" / "commands" / "gmail-sync.md"


class TestGmailQueryOperators(unittest.TestCase):
    def setUp(self):
        self.text = GMAIL_SYNC.read_text(encoding="utf-8")

    def test_query_excludes_sent_and_drafts_explicitly(self):
        self.assertIn(
            "-in:sent -in:drafts",
            self.text,
            "the query must exclude sent/drafts with negative operators, "
            "which keep archived and label-filtered mail in scope",
        )

    def test_query_never_restricts_to_the_inbox(self):
        self.assertNotIn(
            "in:inbox",
            self.text.replace("-in:sent", "").replace("-in:drafts", ""),
            "in:inbox silently drops archived mail and everything a "
            "label-and-archive filter routed past the inbox - exactly the "
            "mail the label search in Step 3.1 exists to find",
        )


class TestCompanyRunKeepsOtherCompaniesMail(unittest.TestCase):
    """`/gmail-sync acme` narrows the open applications to Acme (Step 2.4),
    but the Step 3 query still returns ATS and labelled mail from every
    employer. That mail is unmatched on such a run only because its company
    was filtered out, so Step 8 must neither store its IDs nor move the
    shared `last_sync` past it: either one hides it from the next full run.
    """

    def setUp(self):
        text = GMAIL_SYNC.read_text(encoding="utf-8")
        step_8 = text.split("## Step 8: Update State", 1)[1].split("\n---", 1)[0]
        self.company_rules = [
            p for p in step_8.split("\n\n") if "company argument" in p
        ]

    def test_step_8_has_one_rule_for_company_runs(self):
        self.assertEqual(
            len(self.company_rules), 1,
            "Step 8 must say how a run with a company argument updates state",
        )

    def test_company_run_stores_only_matched_message_ids(self):
        rule = " ".join(self.company_rules)
        self.assertIn("only the IDs of messages matched to", rule)
        self.assertIn("never an unmatched one", rule)

    def test_company_run_leaves_ambiguous_matches_unstored(self):
        """A message naming Acme and another tracked company matches only
        Acme on `/gmail-sync acme`, because Step 5 sees the filtered set.
        Storing it would stop the next full run from flagging it."""
        rule = " ".join(self.company_rules)
        self.assertIn("also names another open application", rule)
        self.assertIn("unfiltered set stays unstored", rule)

    def test_company_run_leaves_last_sync_alone(self):
        self.assertIn("leave `last_sync` unchanged", " ".join(self.company_rules))


class TestCompanyRunNeverWritesAnAmbiguousMatch(unittest.TestCase):
    """Step 8 keeping an ambiguous message out of state is not enough: by
    then Step 5 has already proposed it, because on `/gmail-sync acme` it
    compares each message only with Acme. A message that names Acme and
    another tracked company must be set aside in Step 5, before anything is
    proposed or written, as a full run would. Writing it and leaving its ID
    unstored would also let the next full run propose it a second time.
    """

    def setUp(self):
        self.text = GMAIL_SYNC.read_text(encoding="utf-8")

    def _step(self, heading):
        return self.text.split(heading, 1)[1].split("\n---", 1)[0]

    def test_step_2_keeps_the_unfiltered_set(self):
        step_2 = self._step("## Step 2: Load State")
        self.assertIn("keep the unfiltered set", step_2)

    def test_step_5_checks_company_run_matches_against_the_unfiltered_set(self):
        step_5 = self._step("## Step 5: Classify Each Unprocessed Message")
        company_rules = [p for p in step_5.split("\n\n") if "company run" in p]
        self.assertEqual(len(company_rules), 1)
        self.assertIn("unfiltered set", company_rules[0])
        self.assertIn("propose nothing", company_rules[0])

    def test_step_6_does_not_call_filtered_out_mail_unmatched(self):
        step_6 = self._step("## Step 6: Present Proposed Updates")
        self.assertIn("Left for the next full sync", step_6)



class TestAddressesComeFromTheFullMessage(unittest.TestCase):
    """#928: the connector's `search_threads` list showed `first.last@` as
    `firstlast@` while the headers and `get_thread` kept the dot. A thank-you
    note written to the dotless form bounced; on another mail server it could
    have reached a different person. Outside gmail.com the two spellings are
    different mailboxes, so the search list must never supply an address.
    """

    def setUp(self):
        self.text = GMAIL_SYNC.read_text(encoding="utf-8")

    def _step(self, heading):
        return self.text.split(heading, 1)[1].split("\n---", 1)[0]

    def test_step_4_says_search_results_are_never_an_address_source(self):
        step_4 = self._step("## Step 4: Filter to New Messages")
        self.assertIn("never a source for an email address", step_4)
        self.assertIn("get_thread", step_4)

    def test_step_4_marks_an_unsettled_address_instead_of_guessing(self):
        step_4 = self._step("## Step 4: Filter to New Messages")
        self.assertIn("(address unresolved)", step_4)
        self.assertIn("rather than fall back to the search form", step_4)

    def test_the_recorded_sender_comes_from_the_fetched_message(self):
        notes_line = self.text.split('Source: "<subject>" from <sender>', 1)[1]
        notes_line = notes_line.split("\n3. ", 1)[0]
        self.assertIn("`<sender>`", notes_line)
        self.assertIn("From header", notes_line)

    def test_the_rule_is_an_important_rule(self):
        rules = self.text.split("## Important Rules", 1)[1]
        self.assertIn("\n11. ", rules, "Important Rules must list an 11th rule")
        rule_11 = rules.split("\n11. ", 1)[1].split("\n", 1)[0]
        self.assertIn("search_threads", rule_11)
        self.assertIn("get_thread", rule_11)


if __name__ == "__main__":
    unittest.main()
