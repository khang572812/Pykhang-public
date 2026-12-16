# -*- coding: utf-8 -*-
"""End-of-command review of picks queued with ``pick_loop.Defer`` (IronPython 2.7)."""
import pick_loop


def review(queue, title):
    """Ask which queued picks to retry and with which option -> [(pending, key)]."""
    from pyrevit import forms
    by_label = dict((p.label(), p) for p in queue)
    chosen = forms.SelectFromList.show(
        [p.label() for p in queue], title=u"{} · {} cặp chờ xử lý".format(title, len(queue)),
        multiselect=True, button_name=u"Xử lý các dòng đã tích", width=720, height=420)
    entries = [by_label[c] for c in (chosen or []) if c in by_label]
    if not entries:
        return []
    options = pick_loop.common_options(entries)
    if not options:
        forms.alert(u"Các dòng đã tích không có chung phương án xử lý. Hãy chọn ít dòng hơn.", title=title)
        return []
    labels = [lbl for _, lbl in options]
    picked = forms.CommandSwitchWindow.show(
        labels, message=u"Xử lý {} dòng đã tích bằng cách:".format(len(entries)))
    if picked not in labels:
        return []
    key = options[labels.index(picked)][0]
    return [(e, key) for e in entries]


def summary(counts, title):
    """Show the end tally when something failed or is still waiting."""
    if counts.failed or counts.queue:
        from pyrevit import forms
        lines = [u"Xong {} · Lỗi {} · Còn chờ {}".format(counts.done, counts.failed, len(counts.queue))]
        lines += [u"  " + p.label() for p in counts.queue[:10]]
        forms.alert(u"\n".join(lines), title=title)
