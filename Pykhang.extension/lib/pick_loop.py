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
