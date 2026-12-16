# -*- coding: utf-8 -*-
"""Repeat a Revit pick until the user presses ESC.

No Revit imports at module level, so this imports under CPython and IronPython 2.7.
The caller passes the Revit ``OperationCanceledException`` class in.
"""


def run_until_cancel(pick_fn, handler, cancel_exceptions):
    """Call ``pick_fn()`` repeatedly and feed each result to ``handler(picked)``.

    * ``cancel_exceptions``: exception class or tuple raised by ``pick_fn`` on ESC.
      It ends the loop quietly.
    * ``pick_fn`` returning an empty value (None, empty list) also ends the loop;
      the handler is not called and nothing is counted.
    * ``handler`` owns its Transaction, so each iteration is one Undo step. The
      helper never rolls back earlier iterations.
    * Returns the number of iterations whose handler returned normally.
    * If ``handler`` raises, the loop stops and the exception is re-raised
      unchanged. The count is not returned then; it is attached to the exception
      as ``completed_iterations`` when the exception object accepts attributes.
    """
    completed = 0
    while True:
        try:
            picked = pick_fn()
        except cancel_exceptions:
            return completed
        if not picked:
            return completed
        try:
            handler(picked)
        except Exception as exc:
            try:
                exc.completed_iterations = completed
            except Exception:
                pass
            raise
        completed += 1


class Defer(Exception):
    """Raised by a handler: this pick needs the user's decision, queue it for review.

    ``options``: list of (key, label) the user may choose to retry with.
    """

    def __init__(self, reason, options=()):
        Exception.__init__(self, reason)
        self.reason = reason
        self.options = list(options)


class Pending(object):
    def __init__(self, index, picked, reason, options):
        self.index = index
        self.picked = picked
        self.reason = reason
        self.options = options

    def label(self):
        return u"#{} — {}".format(self.index, self.reason)


class Counts(object):
    """Live tally shown in pick prompts: done / failed / waiting for review."""

    def __init__(self):
        self.done = 0
        self.failed = 0
        self.queue = []

    def text(self):
        return u"✓{} ✗{} ⏸{}".format(self.done, self.failed, len(self.queue))


def common_options(entries):
    """Options every entry offers, in the first entry's order."""
    if not entries:
        return []
    keys = set(k for k, _ in entries[0].options)
    for e in entries[1:]:
        keys &= set(k for k, _ in e.options)
    return [(k, lbl) for k, lbl in entries[0].options if k in keys]


def run_with_review(pick_fn, handler, cancel_exceptions, review=None, retry=None,
                    on_error=None, counts=None):
    """Like ``run_until_cancel`` but each pick ends Done / Failed / Pending.

    * ``handler`` returns -> done; raises ``Defer`` -> queued; raises anything
      else -> ``on_error(picked, exc)`` is called and the loop goes on (without
      ``on_error`` the exception is re-raised as before).
    * After ESC, ``review(queue)`` returns ``[(pending, option_key), ...]`` to
      retry with ``retry(picked, option_key)``; the rest stay skipped.
    * Returns the ``Counts`` (``queue`` holds what was never resolved).
    """
    counts = counts or Counts()
    index = 0
    while True:
        try:
            picked = pick_fn()
        except cancel_exceptions:
            break
        if not picked:
            break
        index += 1
        try:
            handler(picked)
            counts.done += 1
        except Defer as d:
            counts.queue.append(Pending(index, picked, d.reason, d.options))
        except Exception as exc:
            if on_error is None:
                raise
            counts.failed += 1
            on_error(picked, exc)
    if counts.queue and review is not None and retry is not None:
        chosen = review(list(counts.queue)) or []
        for entry, key in chosen:
            try:
                retry(entry.picked, key)
            except Defer as d:
                entry.reason = d.reason
                continue
            except Exception as exc:
                counts.failed += 1
                counts.queue.remove(entry)
                if on_error is None:
                    raise
                on_error(entry.picked, exc)
                continue
            counts.done += 1
            counts.queue.remove(entry)
    return counts
