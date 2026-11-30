[ERI Code · $mode_label · board card $n of $total]
You are working through a task board, one card at a time, in this same conversation. The board so far:

$ledger

Work ONLY on this card:

    #$n $title

$prompt

Keep the change minimal and focused, follow the project's patterns, and verify what you did.
When the card is done, call `board_done` with one or two sentences of what you did. If you cannot
complete it (unclear task, failing tests you cannot fix, work beyond the card), call `board_block`
with the reason instead. Do not start another card: the person starts the board and the runner feeds
the next card.
$guidance
