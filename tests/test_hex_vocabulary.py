import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "hex"))

import contextual_rewrite as rewrite
import vocabulary_review as review


DAY_MS = review.DAY_MS


class BackgroundVocabularyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name) / "review-state.json"
        self.lifecycle = Path(directory.name) / "vocabulary-lifecycle.json"
        self.settings = Path(directory.name) / "settings.json"
        self.settings.write_text(json.dumps({
            "dictation_processing": {"default_mode": {"post_processing": {
                "model": "deepseek/deepseek-v4.1-flash", "variant": "none", "deadline_seconds": 30,
            }}},
            "vocabulary": ["Kobo"],
        }))
        for module, name, value in [
            (review, "STATE_PATH", self.state),
            (review, "LIFECYCLE_PATH", self.lifecycle),
            (rewrite, "SETTINGS_PATH", self.settings),
            (rewrite, "VOCABULARY_LIFECYCLE_PATH", self.lifecycle),
        ]:
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def entry(self, identifier, raw="Use Syncthing.", output=None, kind="dictation", timestamp=None):
        return {
            "id": identifier, "timestamp_ms": timestamp if timestamp is not None else identifier * 1000,
            "raw_text": raw, "final_text": raw if output is None else output, "kind": kind,
        }

    def test_initial_start_skips_existing_history_and_checkpoint_survives_restart(self):
        entries = [self.entry(1), self.entry(2)]
        with patch.object(review, "review_entry") as run:
            cursor = review.load_cursor(entries)
            self.assertEqual(review.process_pending(entries, cursor), (2000, 2))
            run.assert_not_called()
            entries.append(self.entry(3))
            self.assertEqual(review.process_pending(entries, cursor), (3000, 3))
            run.assert_called_once_with(entries[-1], entries)
            self.assertEqual(review.load_cursor(entries), (3000, 3))
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(json.loads(self.state.read_text())), {"version", "last_entry"})

    def test_review_failure_does_not_block_later_deliveries_or_replay_failed_entry(self):
        entries = [self.entry(1), self.entry(2)]
        with patch.object(review, "review_entry", side_effect=[TimeoutError(), 0]) as run:
            cursor = review.process_pending(entries, (0, 0))
            self.assertEqual(run.call_count, 2)
            self.assertEqual(review.load_cursor(entries), (2000, 2))
            review.process_pending(entries, cursor)
            self.assertEqual(run.call_count, 2)

    def test_history_clear_with_reset_ids_does_not_disable_new_reviews(self):
        entry = self.entry(1, timestamp=4000)
        with patch.object(review, "review_entry") as run:
            self.assertEqual(review.process_pending([entry], (3000, 20)), (4000, 1))
            run.assert_called_once()

    def test_original_evidence_excludes_current_future_and_non_dictated_entries(self):
        current = self.entry(5, raw="Use Syncthing.")
        entries = [
            self.entry(1, raw="Use sync thing.", output="Use Syncthing."),
            self.entry(2, kind="typed-text"), self.entry(3, kind="printed"),
            {"id": 4, "timestamp_ms": 4000, "final_text": "Syncthing"},
            current, self.entry(6),
        ]
        previous = review.earlier_originals(entries, current)
        self.assertEqual(previous, ["Use sync thing."])
        candidate = {"term": "Syncthing", "category": "technical", "confidence": "high"}
        self.assertEqual(rewrite.eligible_terms([candidate], current["raw_text"], current["final_text"], [], previous), [])

    def test_first_mention_repeated_within_current_entry_does_not_start_a_review(self):
        current = self.entry(1, raw="Syncthing, Syncthing, Syncthing.")
        with patch.object(rewrite, "generate_from_gemini") as generate:
            self.assertEqual(review.review_entry(current, [current]), 0)
            generate.assert_not_called()

    def test_non_dictations_do_not_start_model_or_vocabulary_calls(self):
        with patch.object(rewrite, "generate_from_gemini") as generate, patch.object(rewrite, "remember_terms") as remember:
            for kind in ["typed-text", "printed", "raw"]:
                current = self.entry(2, kind=kind)
                self.assertEqual(review.review_entry(current, [self.entry(1), current]), 0)
            generate.assert_not_called()
            remember.assert_not_called()

    def test_separate_review_contains_raw_evidence_and_preserves_live_vocabulary(self):
        current = self.entry(2, raw="Restart syncthing.", output="Restart Syncthing.")
        entries = [self.entry(1, raw="I installed Syncthing."), current]
        candidate = {"term": "Syncthing", "category": "technical", "confidence": "high"}

        def generate(prompt, deadline, *, model, effort):
            reference = json.loads(prompt.split("JSON data to review:\n", 1)[1])
            self.assertEqual(reference["verified_repeated_phrases"], ["syncthing"])
            self.assertEqual(reference["current_transcript"], "Restart syncthing.")
            self.assertEqual(reference["pasted_text"], "Restart Syncthing.")
            self.assertEqual(reference["vocabulary"], ["Kobo"])
            self.assertEqual(model, "gemini-3.5-flash-lite")
            self.assertEqual(effort, "low")
            settings = json.loads(self.settings.read_text())
            settings["vocabulary"].append("Syncthing")
            self.settings.write_text(json.dumps(settings))
            return json.dumps({"vocabulary_review": [candidate]})

        with patch.object(rewrite, "generate_from_gemini", side_effect=generate), patch.object(rewrite, "remember_terms", return_value=[]) as remember:
            self.assertEqual(review.review_entry(current, entries), 0)
            self.assertEqual(remember.call_args.args[3], ["Kobo", "Syncthing"])
            self.assertEqual(remember.call_args.args[4], {"model": "gemini/gemini-3.5-flash-lite", "variant": "low"})
            self.assertEqual(remember.call_args.args[-1], ["I installed Syncthing."])

    def test_malformed_review_never_updates_vocabulary(self):
        entries = [self.entry(1), self.entry(2)]
        with patch.object(rewrite, "generate_from_gemini", return_value='{"text":"Use Syncthing."}'), patch.object(rewrite, "remember_terms") as remember:
            with self.assertRaises(ValueError):
                review.review_entry(entries[-1], entries)
            remember.assert_not_called()

    def test_ordinary_terms_generic_phrases_and_vocab_cap_are_rejected(self):
        self.assertEqual(rewrite.MAX_VOCABULARY_TERMS, 50)
        blocked = [
            {"term": "Python", "category": "technical", "confidence": "high"},
            {"term": "Linux", "category": "technical", "confidence": "high"},
            {"term": "Google", "category": "organization", "confidence": "high"},
            {"term": "Shakespeare", "category": "person", "confidence": "high"},
            {"term": "the opencode", "category": "product", "confidence": "high"},
            {"term": "my kobo", "category": "product", "confidence": "high"},
            {"term": "agents md file", "category": "technical", "confidence": "high"},
            {"term": "Shelfmark", "category": "product", "confidence": "high"},
        ]
        text = "Python Linux Google Shakespeare the opencode my kobo agents md file Shelfmark"
        self.assertEqual(rewrite.eligible_terms(blocked, text, text, ["Kobo"], [text]), ["Shelfmark"])
        full = [f"Term{i}" for i in range(rewrite.MAX_VOCABULARY_TERMS)]
        self.assertEqual(rewrite.eligible_terms([blocked[-1]], text, text, full, [text]), [])

    def test_review_skips_model_call_when_over_cap_or_full_without_cold_slot(self):
        now_ms = 100 * DAY_MS
        over = [f"Term{i}" for i in range(rewrite.MAX_VOCABULARY_TERMS + 2)]
        self.settings.write_text(json.dumps({"vocabulary": over}))
        entries = [self.entry(1, raw="Restart Syncthing.", timestamp=now_ms - 1000),
                   self.entry(2, raw="Restart Syncthing.", timestamp=now_ms)]
        with patch.object(rewrite, "generate_from_gemini") as generate:
            self.assertEqual(review.review_entry(entries[-1], entries, now_ms=now_ms), 0)
            generate.assert_not_called()

        # Exactly at cap with all terms still inside 14-day grace period -> no Gemini call.
        full = over[:rewrite.MAX_VOCABULARY_TERMS]
        self.settings.write_text(json.dumps({"vocabulary": full}))
        self.lifecycle.unlink(missing_ok=True)
        with patch.object(rewrite, "generate_from_gemini") as generate:
            self.assertEqual(review.review_entry(entries[-1], entries, now_ms=now_ms), 0)
            generate.assert_not_called()

    def test_first_run_seeding_preserves_grace_period_and_counts_aliases(self):
        now_ms = 100 * DAY_MS
        vocab = [{"term": "onQ", "sounds_like": ["on queue"]}, {"term": "Kobo"}]
        entries = [self.entry(1, raw="Submitted on on queue today.", timestamp=now_ms - DAY_MS)]
        state = review.load_lifecycle(vocab, entries, now_ms)
        self.assertEqual(self.lifecycle.stat().st_mode & 0o777, 0o600)
        self.assertEqual(state["terms"]["onq"]["hits_total"], 1)
        self.assertEqual(state["terms"]["onq"]["added_at_ms"], now_ms)
        self.assertEqual(state["terms"]["kobo"]["last_seen_ms"], now_ms)
        live = review._live_vocab_map(vocab)
        with patch.object(review, "remove_live_term") as remove:
            self.assertEqual(review.prune_vocabulary(state, live, now_ms, force_idle_sweep=True), [])
            remove.assert_not_called()

    def test_idle_decay_and_over_cap_evict_coldest_terms_with_exponential_cooldown(self):
        now_ms = 100 * DAY_MS
        vocab = [f"Term{i}" for i in range(52)]
        terms = {}
        for i, term in enumerate(vocab):
            key = rewrite.term_key(term)
            terms[key] = review._new_term_record(term, ["alias" + str(i)] if i == 0 else [], now_ms - 40 * DAY_MS)
            # Term0 is oldest/idle (40d), Term1 idle 35d, Term2 idle 20d, rest used recently.
            if i == 0:
                terms[key]["last_seen_ms"] = now_ms - 40 * DAY_MS
            elif i == 1:
                terms[key]["last_seen_ms"] = now_ms - 35 * DAY_MS
            elif i == 2:
                terms[key]["last_seen_ms"] = now_ms - 20 * DAY_MS
            else:
                terms[key]["last_seen_ms"] = now_ms - 2 * DAY_MS
                terms[key]["hits_total"] = 5
                terms[key]["recent_hits_ms"] = [now_ms - 2 * DAY_MS]
        state = {"version": 1, "last_prune_ms": 0, "terms": terms}
        live = review._live_vocab_map(vocab)
        removed = []
        with patch.object(review, "remove_live_term", side_effect=lambda t: (removed.append(t), True)[1]):
            review.prune_vocabulary(state, live, now_ms, force_idle_sweep=True)
        # Idle decay removes Term0 and Term1 -> down to 50, so Term2 stays.
        self.assertEqual(removed, ["Term0", "Term1"])
        self.assertEqual(state["terms"]["term0"]["status"], "pruned")
        self.assertEqual(state["terms"]["term0"]["prune_count"], 1)
        self.assertEqual(state["terms"]["term0"]["cooldown_until_ms"], now_ms + 30 * DAY_MS)
        self.assertEqual(state["terms"]["term0"]["readd_min_hits"], 2)
        self.assertEqual(state["terms"]["term2"]["status"], "active")

        # Second prune after cooldown expires doubles cooldown to 60d and bumps readd_min_hits to 3.
        state["terms"]["term0"]["status"] = "active"
        state["terms"]["term0"]["added_at_ms"] = now_ms - 40 * DAY_MS
        state["terms"]["term0"]["last_seen_ms"] = now_ms - 40 * DAY_MS
        live["term0"] = ("Term0", ["alias0"])
        with patch.object(review, "remove_live_term", return_value=True):
            review.prune_vocabulary(state, live, now_ms, force_idle_sweep=True)
        self.assertEqual(state["terms"]["term0"]["prune_count"], 2)
        self.assertEqual(state["terms"]["term0"]["cooldown_until_ms"], now_ms + 60 * DAY_MS)
        self.assertEqual(state["terms"]["term0"]["readd_min_hits"], 3)

    def test_pruned_vs_user_removed_and_manual_readd_and_pending_remove_retry(self):
        now_ms = 100 * DAY_MS
        state = {
            "version": 1,
            "last_prune_ms": now_ms,
            "terms": {
                "alpha": {
                    **review._new_term_record("Alpha", ["alpa"], now_ms - 60 * DAY_MS, prune_count=1, cooldown_until_ms=now_ms - 1000, readd_min_hits=2),
                    "status": "pruned",
                },
                "beta": review._new_term_record("Beta", [], now_ms - 10 * DAY_MS),
                "gamma": {
                    **review._new_term_record("Gamma", [], now_ms - 60 * DAY_MS, prune_count=1, cooldown_until_ms=now_ms + 20 * DAY_MS, readd_min_hits=2),
                    "status": "pruned",
                    "pending_remove": True,
                },
                "delta": {
                    **review._new_term_record("Delta", [], now_ms - 60 * DAY_MS, prune_count=1, cooldown_until_ms=now_ms + 20 * DAY_MS, readd_min_hits=2),
                    "status": "pruned",
                },
            },
        }
        # Beta removed manually -> user_removed. Gamma still live with pending_remove -> retried, NOT re-added.
        # Delta manually re-added -> reset to active with fresh grace period.
        with patch.object(review, "remove_live_term", return_value=True) as remove:
            live = review.reconcile_live_vocabulary(state, ["Gamma", "Delta"], now_ms)
            remove.assert_called_once_with("Gamma")
        self.assertNotIn("gamma", live)
        self.assertEqual(state["terms"]["gamma"]["status"], "pruned")
        self.assertNotIn("pending_remove", state["terms"]["gamma"])
        self.assertEqual(state["terms"]["beta"]["status"], "user_removed")
        self.assertEqual(state["terms"]["delta"]["status"], "active")
        self.assertEqual(state["terms"]["delta"]["prune_count"], 0)
        self.assertEqual(state["terms"]["delta"]["added_at_ms"], now_ms)

        # Alpha cooldown expired: 1 recent hit is blocked (needs 2); 2 hits unblocks and restores alias.
        one_hit = [self.entry(1, raw="Use Alpha today.", timestamp=now_ms - DAY_MS)]
        blocked, aliases = review.compute_blocked_keys(state, one_hit, now_ms)
        self.assertIn("alpha", blocked)
        self.assertIn("beta", blocked)
        two_hits = [
            self.entry(1, raw="Use Alpha today.", timestamp=now_ms - 2 * DAY_MS),
            self.entry(2, raw="Check Alpha again.", timestamp=now_ms - DAY_MS),
        ]
        blocked, aliases = review.compute_blocked_keys(state, two_hits, now_ms)
        self.assertNotIn("alpha", blocked)
        self.assertIn("beta", blocked)
        self.assertEqual(aliases["alpha"], ["alpa"])

    def test_swap_in_at_cap_evicts_cold_slot_only_when_new_term_qualifies(self):
        now_ms = 100 * DAY_MS
        vocab = [f"Keep{i}" for i in range(49)] + ["ColdTerm"]
        self.settings.write_text(json.dumps({"vocabulary": vocab}))
        terms = {}
        for term in vocab:
            key = rewrite.term_key(term)
            rec = review._new_term_record(term, [], now_ms - 30 * DAY_MS)
            if term == "ColdTerm":
                rec["last_seen_ms"] = now_ms - 20 * DAY_MS
                rec["recent_hits_ms"] = [now_ms - 20 * DAY_MS]
            else:
                rec["last_seen_ms"] = now_ms - DAY_MS
                rec["hits_total"] = 5
                rec["recent_hits_ms"] = [now_ms - DAY_MS]
            terms[key] = rec
        review.save_lifecycle({"version": 1, "last_prune_ms": now_ms, "terms": terms})

        entries = [
            self.entry(1, raw="Install Syncthing.", timestamp=now_ms - DAY_MS),
            self.entry(2, raw="Restart Syncthing.", timestamp=now_ms),
        ]
        # Empty candidate list must NOT evict ColdTerm.
        with (patch.object(rewrite, "generate_from_gemini", return_value='{"vocabulary_review":[]}'),
              patch.object(review, "remove_live_term") as remove):
            self.assertEqual(review.review_entry(entries[-1], entries, now_ms=now_ms), 0)
            remove.assert_not_called()

        # Qualified candidate evicts ColdTerm first, then adds Syncthing.
        removed = []
        with (patch.object(rewrite, "generate_from_gemini",
                           return_value='{"vocabulary_review":[{"term":"Syncthing","category":"technical","confidence":"high"}]}'),
              patch.object(review, "remove_live_term", side_effect=lambda t: (removed.append(t), True)[1]),
              patch.object(rewrite, "remember_terms", return_value=["Syncthing"]) as remember):
            self.assertEqual(review.review_entry(entries[-1], entries, now_ms=now_ms), 1)
            self.assertEqual(removed, ["ColdTerm"])
            self.assertEqual(len(remember.call_args.args[3]), 49)
            self.assertIn("coldterm", remember.call_args.kwargs["blocked_keys"])

        saved = json.loads(self.lifecycle.read_text())
        self.assertEqual(saved["terms"]["coldterm"]["status"], "pruned")
        self.assertEqual(saved["terms"]["syncthing"]["status"], "active")


if __name__ == "__main__":
    unittest.main()
