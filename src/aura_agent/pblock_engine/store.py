"""Persona store: the lived memory. Tier 0 version = JSONL + numpy cosine.

Design doc sec 5 (L2 precedents) + sec 8 (learning loop):
- only confirmed outcomes are written as authoritative
- origin:seed cases are tagged and overridable by origin:lived
- versioned snapshots for rollback
- retrieval by cosine similarity over stored embeddings
"""
from __future__ import annotations
from ._log import dbg as print  # Quiet unless AURA_PBLEARN_DEBUG


import contextlib
import json
import os
import shutil
import time
from typing import Optional

import numpy as np

from .schemas import Case, new_case

SNAPSHOT_DIR = "store_versions"


class PersonaStore:
    """One persona's lived memory. MB-scale by construction."""

    def __init__(self, persona: str, root: str, frame_embedder=None):
        self.persona = persona
        self.frame_embedder = frame_embedder   # Optional embedder for framing sim
        self.path = os.path.join(root, f"{persona}_store.jsonl")
        if not os.path.exists(self.path):
            # the trainer writes hyphens as underscores in filenames
            # (found live: 'forecaster-baserate' persona vs
            #  forecaster_baserate_store.jsonl) — accept both spellings
            alt = os.path.join(root, f"{persona.replace('-', '_')}_store.jsonl")
            if os.path.exists(alt):
                self.path = alt
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.cases: list[Case] = []
        self._changed: dict[str, str] = {}     # Case id -> why, logged by the next save
        try:                                   # Not between the two files of a packed save
            with self._locked() if os.path.exists(self._packed_paths()[0]) \
                    else contextlib.nullcontext():
                self._load()
        except OSError:                        # A folder Aura may only read
            self._load()
        self._saw_disk()

    # -- one pblock, several holders ----------------------------------------
    # The running Aura keeps its stores open while a review, another window or
    # the terminal changes the same files. So a store looks at the files again
    # before it is used, and a save writes its own changes INTO what is there.

    def _stamp(self) -> tuple:
        """What the files look like now: a save replaces them, so this changes."""
        out = []
        for f in (self.path, *self._packed_paths()):
            try:
                st = os.stat(f)
                out.append((st.st_mtime_ns, st.st_size, st.st_ino))
            except OSError:
                out.append(None)
        return tuple(out)

    def _saw_disk(self) -> None:
        self._seen = self._stamp()
        self._known = {c.get("id") for c in self.cases}

    def _locked(self):
        try:
            from pathlib import Path

            from ..save_file import lock
        except ImportError:                    # The engine run on its own
            return contextlib.nullcontext()
        return lock(Path(self.path))

    def refresh(self) -> bool:
        """Take in what someone else saved since this store last looked. Its
        own unsaved changes stay. True when something was taken in."""
        if self._stamp() == self._seen:
            return False
        with self._locked():
            self._take_in()
        return True

    def _take_in(self) -> None:
        mine = {c["id"]: c for c in self.cases
                if c.get("id") in self._changed or c.get("id") not in self._known}
        self._load()
        known = {c.get("id") for c in self.cases}
        merged = []
        for c in self.cases:
            own = mine.pop(c.get("id"), None)
            if own is not None and c.get("status") == "retired":
                own["status"], own["valid_to"] = "retired", c.get("valid_to")   # The person's word stays
            merged.append(own if own is not None else c)
        merged += [c for i, c in mine.items() if i not in self._known]
        self.cases = merged
        self._seen, self._known = self._stamp(), known
        self._mat_cache = None

    # -- persistence --------------------------------------------------------

    def _load(self) -> None:
        # tolerant loader (the killed-run lesson): a corrupt line is
        # quarantined and reported, never a crash — partial writes from an
        # interrupted process must not take down the persona
        self.cases = []
        self.corrupt_lines = 0
        self._packed = False
        if self._load_packed():
            return
        if os.path.exists(self.path):
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self.cases.append(json.loads(line))
                    except json.JSONDecodeError:
                        self.corrupt_lines += 1
                        qdir = os.path.join(os.path.dirname(self.path), "quarantine")
                        os.makedirs(qdir, exist_ok=True)
                        qn = os.path.join(qdir, f"corrupt_{int(__import__('time').time())}_{self.corrupt_lines}.line")
                        with open(qn, "w", encoding="utf-8") as q:
                            q.write(line)
        if self.corrupt_lines:
            print(f"[store] loaded {len(self.cases)} cases, "
                  f"{self.corrupt_lines} corrupt line(s) quarantined", flush=True)

    # -- packed form ----------------
    # <name>_embeddings.npy (float32 [N, D]) + <name>_meta.jsonl (one row per
    # case, same order, no embedding field). ~79% smaller than the JSONL form,
    # one np.load instead of parsing JSON, same results. Preferred when it is
    # at least as new as the JSONL store; a store loaded packed saves packed.
    def _packed_paths(self) -> tuple[str, str]:
        base = self.path[:-len("_store.jsonl")] if self.path.endswith("_store.jsonl") \
            else self.path
        return base + "_embeddings.npy", base + "_meta.jsonl"

    def _load_packed(self) -> bool:
        npy, meta = self._packed_paths()
        if not (os.path.exists(npy) and os.path.exists(meta)):
            return False
        # An empty JSONL is only the marker Aura finds the pblock by: a copied
        # folder gives it a newer date, and it must not hide the packed cases
        if os.path.exists(self.path) and os.path.getsize(self.path) > 0 and \
                os.path.getmtime(self.path) > max(os.path.getmtime(npy), os.path.getmtime(meta)):
            return False                    # The JSONL learned something newer
        from array import array
        E = np.load(npy, allow_pickle=False).astype(np.float32, copy=False)
        rows = []
        with open(meta, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
        if len(rows) != len(E):
            print(f"[store] packed {npy}: {len(E)} embeddings vs {len(rows)} rows — "
                  "using the JSONL store", flush=True)
            return False
        for r, e in zip(rows, E):
            if r.pop("_noemb", False):
                r["embedding"] = None
            else:
                a = array("f")
                a.frombytes(np.ascontiguousarray(e, dtype=np.float32).tobytes())
                r["embedding"] = a              # Compact, truthy, np.asarray-able
            r.setdefault("embedding", None)
        self.cases = rows
        self._packed = True
        return True

    def _save_packed(self) -> None:
        npy, meta = self._packed_paths()
        dim = next((len(c["embedding"]) for c in self.cases if c.get("embedding") is not None), 384)
        E = np.zeros((len(self.cases), dim), dtype=np.float32)
        tmp_meta = meta + ".tmp"
        with open(tmp_meta, "w", encoding="utf-8") as f:
            for i, c in enumerate(self.cases):
                row = {k: v for k, v in c.items() if k != "embedding"}
                if c.get("embedding") is None:
                    row["_noemb"] = True
                else:
                    E[i] = np.asarray(c["embedding"], dtype=np.float32)
                f.write(json.dumps(row) + "\n")
        tmp_npy = npy + ".tmp.npy"
        np.save(tmp_npy, E)
        os.replace(tmp_npy, npy)
        os.replace(tmp_meta, meta)

    def pack(self) -> tuple[str, str]:
        """Write the packed form of this store (keeps every case, superseded
        and retired ones too — the bi-temporal history stays). Returns the
        two paths."""
        self._save_packed()
        self._packed = True
        self._saw_disk()
        return self._packed_paths()

    def mark(self, case: Case, why: str) -> None:
        """This case was changed: the next save writes its new state to the
        event log, so the log alone can rebuild it."""
        self._changed[case["id"]] = why

    def save(self) -> None:
        with self._locked():
            if self._stamp() != self._seen:
                if any(self._seen) and not any(self._stamp()):
                    self._changed = {}
                    return                     # Deleted meanwhile: it stays deleted
                self._take_in()
            self._write()
            self._saw_disk()
        changed, self._changed = self._changed, {}
        if changed:
            for c in self.cases:
                if c["id"] in changed:
                    self.log_event("set", {"why": changed[c["id"]], "case": {
                        k: v for k, v in c.items()
                        if k not in ("embedding", "framing_embedding")}})

    def rematch(self, embed) -> int:
        """Lessons saved while MiniLM couldn't run carry a word-count embedding
        that nothing finds afterwards. Give them a MiniLM one (`embed`), made
        from the same text. Only the embeddings change. Returns how many."""
        from .working_state import HashEmbedder, made_by_words
        words = HashEmbedder()

        def again(c: Case, old) -> list[float]:
            texts = (c["framing"], (c.get("situation") or "")[:300] + " " + c["framing"],
                     c.get("situation") or "")
            old = np.asarray(old, dtype=np.float32).ravel()
            same = [t for t in texts if len(old) == words.dim
                    and float(old @ np.asarray(words.embed(t), dtype=np.float32)) > 0.999]
            return embed(same[0] if same else texts[0] if c.get("kind") == "habit" else texts[1])

        new = {}
        for c in self.cases:
            if c.get("origin") == "seed":
                continue                       # Training always uses MiniLM
            got = {k: again(c, c[k]) for k in ("embedding", "framing_embedding")
                   if c.get(k) is not None and made_by_words(c[k])}
            if got:
                new[c["id"]] = (c["framing"], got)
        if not new:
            return 0
        with self._locked():
            if self._stamp() != self._seen:
                self._take_in()
            n = 0
            for c in self.cases:
                framing, got = new.get(c["id"], (None, None))
                if got and c["framing"] == framing:       # Its words weren't changed meanwhile
                    c.update(got)
                    n += 1
            self._write()
            self._saw_disk()
        self._mat_cache = None
        return n

    def _write(self) -> None:
        if getattr(self, "_packed", False):
            self._save_packed()
            return
        # atomic write: temp file + rename — a killed process can never
        # leave a half-written store
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for c in self.cases:
                f.write(json.dumps(c, default=list) + "\n")   # Compact embeddings too
        os.replace(tmp, self.path)

    def snapshot(self, label: str = "") -> str:
        os.makedirs(os.path.join(os.path.dirname(self.path), SNAPSHOT_DIR),
                    exist_ok=True)
        name = f"{self.persona}_{label or int(time.time())}.jsonl"
        dest = os.path.join(os.path.dirname(self.path), SNAPSHOT_DIR, name)
        if getattr(self, "_packed", False):
            for src in self._packed_paths():          # The packed pair is the store
                if os.path.exists(src):
                    shutil.copy2(src, dest[:-len(".jsonl")] + os.path.basename(src)[len(self.persona):])
        elif os.path.exists(self.path):
            shutil.copy2(self.path, dest)
        return dest

    # -- writing (learning loop: only confirmed outcomes become authoritative)

    def add_case(self, situation: str, framing: str, outcome: str, *,
                 confirmed: bool, origin: str = "lived",
                 task_summary: str = "", embedding: Optional[list[float]] = None,
                 persist: bool = True
                 ) -> Case:
        c = new_case(self.persona, situation, framing, outcome,
                     confirmed, origin, task_summary)
        # JSON-safe embedding: numpy arrays -> plain float lists
        if embedding is not None and not isinstance(embedding, list):
            embedding = np.asarray(embedding, dtype=np.float32).reshape(-1).tolist()
        c["embedding"] = embedding
        self.cases.append(c)
        self.log_event("add", {"case": c})
        if persist:
            self.save()      # Deferred mode (persist=False) -> caller saves once
        return c


    # -- two-stage writeback (candidate -> pending -> active) ------
    # Design: lived lessons never overwrite authority on arrival. A new case
    # starts as "candidate"; promotion to "pending" needs corroboration or
    # explicit user confirmation; "pending" -> "active" on second independent
    # corroboration or review. Supersession — never deletion — handles
    # contradiction with an active case (bi-temporal: old gets valid_to).

    PROMOTE_MIN_CORROBORATION = 2   # Independent confirmations to go active
    CANDIDATE_SIM = 0.85            # Near-dupe threshold for corroboration match

    def propose_case(self, situation: str, framing: str, outcome: str, *,
                     origin: str = "lived", origin_ref: str = "",
                     embedding: Optional[list[float]] = None,
                     task_summary: str = "") -> Case:
        """Stage 1: every learned case arrives as a candidate."""
        self.refresh()
        if embedding is not None and not isinstance(embedding, list):
            embedding = np.asarray(embedding, dtype=np.float32).reshape(-1).tolist()
        c = new_case(self.persona, situation, framing, outcome,
                     confirmed=False, origin=origin, task_summary=task_summary)
        c["embedding"] = embedding
        c["origin_ref"] = origin_ref
        c["status"] = "candidate"
        c["confidence"] = 0.3
        c["framing_embedding"] = np.asarray(
            self.frame_embedder.embed(framing) if self.frame_embedder
            else embedding, dtype=np.float32).reshape(-1).tolist() if (self.frame_embedder or embedding) else None
        # the same lesson from the same task again is not new and proves
        # nothing: no copy is stored, nothing is strengthened
        dup = self._find_duplicate(c)
        if dup is not None:
            return dup
        # corroboration: the same lesson from a DIFFERENT task — the existing
        # case is strengthened (and promoted when proven often enough); no
        # copy is stored
        ally = self._find_corroboration(c)
        if ally is not None:
            ally["corroboration_count"] = int(ally.get("corroboration_count") or 0) + 1
            ally["confidence"] = min(1.0, float(ally.get("confidence") or 0.3) + 0.25)
            refs = list(ally.get("corroborated_by") or [])
            if origin_ref and origin_ref not in refs:
                refs.append(origin_ref)
            ally["corroborated_by"] = refs
            if ally.get("status") != "active" and \
                    ally["corroboration_count"] + 1 >= self.PROMOTE_MIN_CORROBORATION:
                ally["status"] = "active"
                ally["confirmed"] = True
                ally["confidence"] = min(1.0, ally["confidence"] + 0.2)
            self.mark(ally, "corroborated")
            self.save()
            return ally
        # contradiction: does this clash with an ACTIVE case?
        for other in self.active_cases():
            if embedding and other.get("embedding"):
                sim = float(np.asarray(embedding, dtype=np.float32) @
                            np.asarray(other["embedding"], dtype=np.float32))
                if sim >= self.CANDIDATE_SIM and self._stances_conflict(c, other):
                    c["contradicts"] = sorted(set(c["contradicts"] + [other["id"]]))
        self.cases.append(c)
        self.log_event("add", {"case": c})
        self.save()
        return c

    def _find_corroboration(self, c: Case) -> Optional[Case]:
        """Corroboration = same LESSON (framing), different situation.
        Matches on framing text (exact-ish) OR framing-embedding similarity.
        Situation similarity is deliberately NOT the criterion: two different
        situations confirming one lesson is exactly what corroboration means."""
        return self._same_lesson(c, same_task=False)

    def _find_duplicate(self, c: Case) -> Optional[Case]:
        """The same lesson already learned from the same task (origin_ref)."""
        if not c.get("origin_ref"):
            return None
        return self._same_lesson(c, same_task=True)

    def _same_lesson(self, c: Case, same_task: bool) -> Optional[Case]:
        """A lived case teaching the same lesson (same framing text, or a
        framing embedding at least 0.90 similar), from the same task
        (same_task) or from a different one (independent proof). Seed rows
        and retired / superseded cases never match."""
        fe = self._frame_emb(c)
        ref = c.get("origin_ref") or ""
        want = c["framing"].strip().lower()
        for other in self.cases:
            if other["id"] == c["id"] or other.get("origin") == "seed":
                continue
            if other.get("status") not in ("candidate", "pending", "active"):
                continue
            if ref and ((other.get("origin_ref") or "") == ref) != same_task:
                continue
            if not ref and same_task:
                continue
            if other["framing"].strip().lower() == want:
                return other
            if fe is None:
                continue
            oe = self._frame_emb(other)
            if oe is not None and float(fe @ oe) >= 0.90:
                return other
        return None

    def _frame_emb(self, c: Case) -> Optional[np.ndarray]:
        fe = c.get("framing_embedding")
        if fe:
            return np.asarray(fe, dtype=np.float32)
        return None

    @staticmethod
    def _stances_conflict(a: Case, b: Case) -> bool:
        """v0 stance conflict: negation markers or opposing keywords."""
        neg = {"never", "no exceptions", "do not", "don't", "avoid", "reject"}
        pos = {"always", "must", "required", "should"}
        fa, fb = (a["framing"] + " " + a["outcome"]).lower(), \
                 (b["framing"] + " " + b["outcome"]).lower()
        a_neg = any(n in fa for n in neg)
        b_neg = any(n in fb for n in neg)
        # same topic (high sim already), opposite polarity
        return a_neg != b_neg

    def promote(self, case_id: str, *, by: str = "user") -> bool:
        """Stage 2: explicit promotion (user confirm or reviewer)."""
        for c in self.cases:
            if c["id"] == case_id and c["status"] in ("candidate", "pending"):
                c["status"] = "active"
                c["confirmed"] = True
                c["confidence"] = min(1.0, c["confidence"] + 0.3)
                c["corroboration_count"] += 1
                self.mark(c, f"promoted by {by}")
                self.save()
                return True
        return False

    def supersede(self, old_id: str, new_case_id: str) -> bool:
        """Bi-temporal supersession: old stays queryable, loses authority."""
        now = time.time()
        for c in self.cases:
            if c["id"] == old_id:
                c["status"] = "superseded"
                c["valid_to"] = now
                c["superseded_by"] = new_case_id
                self.mark(c, "superseded")
                self.save()
                return True
        return False


    def resolve_seed_conflict(self, seed_a_id: str, seed_b_id: str,
                              lived_case: Case) -> dict:
        """TANGLE rule (0.6): when a lived case contradicts two seed cases
        that themselves conflict, DO NOT pick a winner automatically.
        Preserve BOTH seeds (each still valid history), wire contradicts
        edges, mark the lived case as the current authority, and return
        the tangle descriptor for the alert-not-ask UX layer.
        Auto-resolution is deferred to the agent-arbitration step with
        full evidence; the user is alerted, never asked to adjudicate."""
        ids = {seed_a_id, seed_b_id}
        a = next((c for c in self.cases if c["id"] == seed_a_id), None)
        b = next((c for c in self.cases if c["id"] == seed_b_id), None)
        if a is None or b is None:
            return {"tangled": False, "reason": "seed id not found"}
        # wire the mutual contradiction
        if b["id"] not in a["contradicts"]:
            a["contradicts"] = sorted(set(a["contradicts"] + [b["id"]]))
        if a["id"] not in b["contradicts"]:
            b["contradicts"] = sorted(set(b["contradicts"] + [a["id"]]))
        # lived case edges to both
        for sid in ids:
            if sid not in lived_case["contradicts"]:
                lived_case["contradicts"] = sorted(
                    set(lived_case["contradicts"] + [sid]))
        for c in (a, b, lived_case):
            self.mark(c, "seeds in conflict")
        self.save()
        return {"tangled": True,
                "seeds": [a["id"], b["id"]],
                "authority": lived_case["id"],
                "action": "agent_arbitration_pending",
                "user_alert": "two seed rules conflict; lived evidence kept "
                              "as interim authority; arbitration suggested"}

    def active_cases(self) -> list[Case]:
        return [c for c in self.cases
                if c.get("status", "active") == "active" and c["confirmed"]]

    def valid_at(self, ts: float) -> list[Case]:
        """Bi-temporal query: what did the persona know at time ts?"""
        return [c for c in self.cases
                if c.get("valid_from", c["timestamp"]) <= ts
                and (c.get("valid_to") is None or c.get("valid_to") > ts)]

    def confirm_case(self, case_id: str) -> bool:
        for c in self.cases:
            if c["id"] == case_id:
                c["confirmed"] = True
                self.mark(c, "confirmed")
                self.save()
                return True
        return False


    # -- event log ------------------------------------------------------------
    # Every lesson learned here is logged when it arrives ("add") and each time
    # it changes ("set", its whole new state). The trained seed cases are not in
    # the log: they come from the pblock's own files.

    EVENT_LOG = "store_events"

    def _event_path(self) -> str:
        return os.path.join(os.path.dirname(self.path),
                            self.EVENT_LOG, f"{self.persona}_events.jsonl")

    def log_event(self, kind: str, payload: dict) -> None:
        d = os.path.join(os.path.dirname(self.path), self.EVENT_LOG)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{self.persona}_events.jsonl"), "a",
                  encoding="utf-8") as f:
            f.write(json.dumps({"ts": time.time(), "kind": kind,
                                "payload": payload}, default=list) + "\n")

    def _embed_for(self, c: Case):
        """A case's embedding made again, from the text it was made from."""
        if self.frame_embedder is None:
            return None
        text = c["framing"] if c.get("kind") == "habit" else \
            (c.get("situation") or "")[:300] + " " + (c.get("framing") or "")
        return [float(x) for x in np.asarray(self.frame_embedder.embed(text)).ravel()]

    def replay_events(self, after_ts: float = 0.0) -> int:
        """Bring the cases in memory up to date from the event log (events
        after a timestamp). Returns how many events were applied."""
        p = self._event_path()
        if not os.path.exists(p):
            return 0
        applied = 0
        byid = {c["id"]: c for c in self.cases}
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    kind, pl = e["kind"], e["payload"]
                    if e["ts"] <= after_ts:
                        continue
                except (ValueError, KeyError, TypeError):
                    continue                    # A line cut off by a killed run
                if kind in ("add", "set"):
                    new = pl["case"]
                    c = byid.get(new["id"])
                    if c is None:
                        c = byid[new["id"]] = {}
                        self.cases.append(c)
                    keep = {k: c[k] for k in ("embedding", "framing_embedding") if k in c}
                    c.clear()
                    c.update(keep)
                    c.update(new)
                elif kind == "promote" and pl["id"] in byid:         # Older logs
                    byid[pl["id"]].update(status="active", confirmed=True)
                elif kind == "supersede" and pl["old_id"] in byid:   # Older logs
                    byid[pl["old_id"]].update(status="superseded", valid_to=pl.get("ts"),
                                              superseded_by=pl.get("new_id"))
                else:
                    continue
                applied += 1
        for c in self.cases:
            if c.get("embedding") is None:
                c["embedding"] = self._embed_for(c)
        self._mat_cache = None
        return applied

    def erasure_drill(self) -> dict:
        """Can the lessons learned here be rebuilt from the log alone? Rebuilds
        them beside the store and compares every field. The store is not
        touched. A lesson from before the log kept everything is named."""
        def plain(c):
            return json.dumps({k: v for k, v in c.items()
                               if k not in ("embedding", "framing_embedding")},
                              sort_keys=True, default=list)
        lived = {c["id"]: plain(c) for c in self.cases if c.get("origin") != "seed"}
        real, self.cases = self.cases, []
        try:
            n = self.replay_events()
            back = {c["id"]: plain(c) for c in self.cases}
        finally:
            self.cases, self._mat_cache = real, None
        missing = [i for i in lived if i not in back]
        differ = [i for i in lived if i in back and back[i] != lived[i]]
        return {"events_replayed": n, "lessons": len(lived), "missing": missing,
                "differ": differ, "passed": not missing and not differ}

    # -- retrieval -----------------------------------------------------------

    def _matrix(self) -> tuple[Optional[np.ndarray], list[int]]:
        idx, vecs = [], []
        for i, c in enumerate(self.cases):
            if c["embedding"] is not None:
                idx.append(i)
                vecs.append(c["embedding"])
        if not idx:
            return None, []
        return np.asarray(vecs, dtype=np.float32), idx

    def retrieve(self, query_emb: list[float], k: int = 5,
                 min_similarity: float = 0.25
                 ) -> list[tuple[Case, float]]:
        self.refresh()
        if not self.cases:
            return []
        # the normalized matrix is built once and reused until a case is
        # added (115k rows: ~260 ms to build, ~5 ms to search)
        key = (len(self.cases), id(self.cases[-1]))
        cache = getattr(self, "_mat_cache", None)
        if cache is None or cache[0] != key:
            mat, idx = self._matrix()
            if mat is None:
                return []
            mat_n = mat / (np.linalg.norm(mat, axis=1, keepdims=True) + 1e-9)
            self._mat_cache = (key, mat_n, idx)
        _, mat_n, idx = self._mat_cache
        q = np.asarray(query_emb, dtype=np.float32).ravel()
        q_n = q / (np.linalg.norm(q) + 1e-9)
        sims = mat_n @ q_n
        # The two-stage law at READ time: only active lessons influence the
        # model — candidates wait for corroboration, superseded/retired rows
        # are history — and step noise never does
        from .quality import is_fragment
        order = np.argsort(-sims)
        out = []
        for j in order:
            if len(out) >= k:
                break
            sim = float(sims[j])
            if sim < min_similarity:
                break                      # Sorted: the rest are lower
            c = self.cases[idx[j]]
            if c.get("status", "active") != "active":
                continue
            if c.get("kind") == "habit":
                continue                   # A person's habits: briefed on their own (habits.py)
            if c.get("origin") not in ("seed", "user") and is_fragment(c.get("framing", "")):
                continue                   # Step noise; what the person taught never is
            # lived cases outrank seeds at equal similarity (design doc sec 8)
            if c["origin"] == "seed":
                sim *= 0.95
            out.append((c, sim))
        return sorted(out, key=lambda t: -t[1])

    # -- conflict resolution: lived beats seed on same territory -------------

    def resolve_seed_conflicts(self, query_emb: list[float]) -> list[str]:
        """Demote seed cases that lived experience contradicts (sec 8 rule)."""
        mat, idx = self._matrix()
        if mat is None:
            return []
        changed = []
        seeds = [(i, self.cases[i]) for i in idx
                 if self.cases[i]["origin"] == "seed" and self.cases[i]["confirmed"]
                 and self.cases[i].get("status", "active") == "active"]
        lived = [(i, self.cases[i]) for i in idx
                 if self.cases[i]["origin"] == "lived" and self.cases[i]["confirmed"]
                 and self.cases[i].get("status", "active") == "active"]
        if not seeds or not lived:
            return []
        lvecs = np.asarray([c["embedding"] for _, c in lived], dtype=np.float32)
        lvecs = lvecs / (np.linalg.norm(lvecs, axis=1, keepdims=True) + 1e-9)
        q = np.asarray(query_emb, dtype=np.float32)
        q = q / (np.linalg.norm(q) + 1e-9)
        for i, sc in seeds:
            sv = np.asarray(sc["embedding"], dtype=np.float32)
            sv = sv / (np.linalg.norm(sv) + 1e-9)
            # find the most similar lived case
            best = int(np.argmax(lvecs @ sv))
            li, lc = lived[best]
            # similar territory, different confirmed outcome -> lived wins
            if float(lvecs[best] @ sv) > 0.85 and lc["outcome"] != sc["outcome"]:
                sc["confirmed"] = False
                sc["outcome"] = f"[overridden by lived case {lc['id']}] " + sc["outcome"]
                # retrieval reads the status: out of use, kept as history
                sc["status"] = "superseded"
                sc["valid_to"] = time.time()
                sc["superseded_by"] = lc["id"]
                self.mark(sc, "overridden by lived experience")
                changed.append(sc["id"])
        if changed:
            self.save()
        return changed



    def dedupe(self) -> dict:
        """Item 8 (spec v3): merge framings with cosine >= CANDIDATE_SIM.
        Keep the strongest (confidence, then corroboration); fold attributed
        outcomes + marks into it; supersede the rest (bi-temporal, no
        deletion). Run between waves. Returns {'merged': n}."""
        merged = 0
        cases = self.cases
        for i in range(len(cases)):
            c = cases[i]
            if c.get("status") != "active" or c.get("embedding") is None:
                continue
            for j in range(i + 1, len(cases)):
                d = cases[j]
                if d.get("status") != "active" or d.get("embedding") is None:
                    continue
                if d["id"] == c["id"]:
                    continue
                sim = float(np.asarray(c["embedding"], dtype=np.float32) @
                            np.asarray(d["embedding"], dtype=np.float32))
                if sim < self.CANDIDATE_SIM:
                    continue
                if (c["confidence"], c.get("corroboration_count", 0)) >=                    (d["confidence"], d.get("corroboration_count", 0)):
                    strong, weak = c, d
                else:
                    strong, weak = d, c
                strong["corroboration_count"] = strong.get(
                    "corroboration_count", 0) + 1
                for k in ("attributed_ok", "attributed_fail"):
                    strong[k] = strong.get(k, 0) + d.get(k, 0)
                strong["failure_marks"] = max(strong.get("failure_marks", 0),
                                              d.get("failure_marks", 0))
                strong["confidence"] = max(strong["confidence"],
                                           d["confidence"])
                self.mark(strong, "merged")
                self.supersede(d["id"], strong["id"])
                merged += 1
        if merged:
            self.save()
        return {"merged": merged}

    def __len__(self) -> int:
        return len(self.cases)
