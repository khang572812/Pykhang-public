# -*- coding: utf-8 -*-
"""Task-local transaction path for the duct order drawing (TASK-015 R4 & R7).

Shared manage_actions.atomic is intentionally left unchanged. This module:
- checks return values AND verifies actual GetStatus() at EVERY boundary
  (Group Start, Transaction Start, Commit, Verify, Assimilate, RollBack);
- detects and rejects divergent status returns (e.g. return code 'Committed' or 'Started'
  while actual GetStatus() is still 'Pending' or 'Started');
- enforces that an unresolved child transaction (Pending / Started after failed RollBack)
  strictly prevents parent TransactionGroup rollback or disposal;
- enforces that an unresolved parent group (Pending / Started after Assimilate or failed RollBack)
  is never disposed and never reported as success;
- verifies the result after Commit and before Assimilate;
- suppresses rollback-success text until rollback is verified terminal;
- never disposes any handle until verified terminal;
- reports unresolved states explicitly with full diagnostic states;
- R7: if Started rolls back successfully during cleanup, reports actual RolledBack
  and clears unresolved state.
"""
from __future__ import unicode_literals

TERMINAL = ('Committed', 'RolledBack', 'Failed', 'Cancelled')


class TransactionError(RuntimeError):
    """Raised with a Vietnamese user message and the final observed states."""

    def __init__(self, message, states):
        RuntimeError.__init__(self, message)
        self.states = states


def _name(status):
    return getattr(status, 'name', None) or str(status)


def _is_terminal(status_name):
    return status_name in TERMINAL or status_name == 'NotStarted'


def run(group, transaction, action, verify):
    """Run action inside group/transaction. Returns the action result on verified success.

    Raises TransactionError when the state cannot be proven terminal or verify fails.
    """
    states = {}

    # 1. Start parent TransactionGroup: verify return code AND GetStatus()
    try:
        group_ret = _name(group.Start())
    except Exception as ex:
        states['group'] = 'Exception'
        states['group_error'] = str(ex)
        raise TransactionError('Lỗi khi mở nhóm Undo ({}). Không có thay đổi nào được ghi.'.format(ex), states)

    states['group_start_return'] = group_ret
    group_status = _name(group.GetStatus()) if group is not None else 'NotStarted'
    states['group'] = group_status

    if group_ret != 'Started' or group_status != 'Started':
        if group_status == 'Started':
            cleanup_error = _cleanup(group, None, states)
            if cleanup_error is not None:
                raise cleanup_error
            raise TransactionError(
                'Mở nhóm Undo không thành công (Start={}); đã hoàn tác.'.format(group_ret), states)
        if not _is_terminal(group_status):
            states['final'] = {'transaction': 'NotStarted', 'group': group_status}
            states['unresolved'] = ['group']
            raise TransactionError(
                'Nhóm Undo ở trạng thái không xác định (Start={}, Status={}); không thể giải phóng.'.format(
                    group_ret, group_status), states)
        raise TransactionError(
            'Không mở được nhóm Undo (Start={}, Status={}); không có thay đổi nào được ghi.'.format(
                group_ret, group_status), states)

    # 2. Start child Transaction: verify return code AND GetStatus()
    try:
        tx_ret = _name(transaction.Start())
    except Exception as ex:
        tx_ret = 'Exception'
        states['transaction_error'] = str(ex)

    states['transaction_start_return'] = tx_ret
    tx_status = _name(transaction.GetStatus()) if transaction is not None else 'NotStarted'
    states['transaction'] = tx_status

    if tx_ret != 'Started' or tx_status != 'Started':
        if not _is_terminal(tx_status):
            # Child is unresolved; prevent parent rollback and disposal!
            states['final'] = {'transaction': tx_status, 'group': _name(group.GetStatus())}
            states['unresolved'] = ['transaction']
            raise TransactionError(
                'Transaction con ở trạng thái không xác định (Start={}, Status={}); '
                'không thể hoàn tác hay giải phóng TransactionGroup cha.'.format(tx_ret, tx_status),
                states
            )
        cleanup_error = _cleanup(group, None, states)
        if cleanup_error is not None:
            raise cleanup_error
        raise TransactionError(
            'Không mở được Transaction (Start={}, Status={}); không có thay đổi nào được ghi.'.format(
                tx_ret, tx_status), states)

    # 3. Execute action
    try:
        result = action()

        # 4. Commit child transaction: verify return code AND GetStatus()
        try:
            commit_ret = _name(transaction.Commit())
        except Exception as ex:
            commit_ret = 'Exception'
            states['transaction_commit_error'] = str(ex)

        states['transaction_commit_return'] = commit_ret
        tx_status = _name(transaction.GetStatus())
        states['transaction'] = tx_status

        if commit_ret != 'Committed' or tx_status != 'Committed':
            raise TransactionError(
                'Revit không chấp nhận thay đổi (Commit={}, Status={}). Đang hoàn tác...'.format(
                    commit_ret, tx_status), states)

        # 5. Post-Commit verification
        try:
            verify(result)
        except Exception as ex:
            raise TransactionError('Kiểm tra sau Commit thất bại: {}'.format(ex), states)

        # 6. Assimilate parent TransactionGroup: verify return code AND GetStatus()
        try:
            assimilate_ret = _name(group.Assimilate())
        except Exception as ex:
            assimilate_ret = 'Exception'
            states['group_assimilate_error'] = str(ex)

        states['group_assimilate_return'] = assimilate_ret
        group_status = _name(group.GetStatus())
        states['group'] = group_status

        if assimilate_ret != 'Committed' or group_status != 'Committed':
            if group_status == 'Pending':
                states['final'] = {'transaction': tx_status, 'group': group_status}
                states['unresolved'] = ['group']
                raise TransactionError(
                    'Không gộp được nhóm Undo: trạng thái Pending (Assimilate={}, Status={}); '
                    'không thể giải phóng TransactionGroup cha.'.format(assimilate_ret, group_status),
                    states
                )
            raise TransactionError(
                'Không gộp được nhóm Undo (Assimilate={}, Status={}).'.format(
                    assimilate_ret, group_status), states)

        # 7. Both successfully committed and verified: safely dispose
        _dispose(group, transaction)
        return result

    except TransactionError as ex:
        failure = ex
    except Exception as ex:
        failure = TransactionError('Lỗi trong lúc tạo bản vẽ: {}'.format(ex), states)

    cleanup_error = _cleanup(group, transaction, states)
    if cleanup_error is not None:
        cleanup_error.states.setdefault('cause', str(failure))
        raise cleanup_error
    raise failure


def _dispose(group, transaction):
    for handle in (transaction, group):
        if handle is not None:
            handle.Dispose()


def _cleanup(group, transaction, states):
    """Roll back only what is still open. Returns a TransactionError if state is unresolved.

    Enforces the strict invariants:
    - Never attempt parent rollback or disposal if child is unresolved.
    - Check actual GetStatus() after every RollBack call.
    - If RollBack returns RolledBack but GetStatus() is still Started or Pending,
      treat as unresolved!
    - Never dispose any handle until both child and parent are proven terminal.
    - Suppress rollback-success messages until verified terminal.
    - R7: If Started rolls back successfully, report actual RolledBack and clear unresolved state.
    """
    # 1. Resolve child transaction first if present
    if transaction is not None:
        tx_status = _name(transaction.GetStatus())
        if tx_status == 'Started':
            try:
                rb_ret = _name(transaction.RollBack())
            except Exception as ex:
                rb_ret = 'Exception'
                states['transaction_rollback_error'] = str(ex)
            states['transaction_rollback_return'] = rb_ret
        tx_status = _name(transaction.GetStatus())
        states['transaction'] = tx_status
        if not _is_terminal(tx_status):
            final_group = _name(group.GetStatus()) if group is not None else 'NotStarted'
            states['final'] = {'transaction': tx_status, 'group': final_group}
            states['unresolved'] = ['transaction']
            return TransactionError(
                'Transaction con chưa kết thúc ({}); không thể hoàn tác hay giải phóng TransactionGroup cha. '
                'Kiểm tra Revit trước khi tiếp tục.'.format(tx_status),
                states
            )

    # 2. Child is terminal (or None). Now safely resolve parent group if still open.
    if group is not None:
        group_status = _name(group.GetStatus())
        if group_status == 'Started':
            try:
                rb_ret = _name(group.RollBack())
            except Exception as ex:
                rb_ret = 'Exception'
                states['group_rollback_error'] = str(ex)
            states['group_rollback_return'] = rb_ret
        group_status = _name(group.GetStatus())
        states['group'] = group_status
        if not _is_terminal(group_status):
            final_tx = _name(transaction.GetStatus()) if transaction is not None else 'NotStarted'
            states['final'] = {'transaction': final_tx, 'group': group_status}
            states['unresolved'] = ['group']
            return TransactionError(
                'Không xác nhận được trạng thái hoàn tác của TransactionGroup ({}). '
                'Chưa đóng nhóm Undo; kiểm tra Revit trước khi tiếp tục.'.format(group_status),
                states
            )

    # 3. Both are verified terminal: clear any speculative unresolved flag and safely dispose both handles
    states.pop('unresolved', None)
    final_tx = _name(transaction.GetStatus()) if transaction is not None else 'NotStarted'
    final_group = _name(group.GetStatus()) if group is not None else 'NotStarted'
    states['final'] = {'transaction': final_tx, 'group': final_group}
    _dispose(group, transaction)
    return None
