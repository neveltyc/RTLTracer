-- trace: the gating chain of a statement or a statement-less call binding.
-- branch_ancestor makes this one indexed lookup; reads come from
-- branch_ref per level.
SELECT v.depth,
       v.branch_kind,
       v.sense,
       v.case_kind,
       v.check_kind,
       v.static_taken,
       v.ordinal,
       v.labels,
       v.iter_name,
       v.iter_first,
       v.iter_step,
       v.iter_count,
       v.src_line,
       (SELECT group_concat(n.net_name)
          FROM branch_ref r JOIN v_net n ON n.net_id = r.net_id
         WHERE r.branch_id = v.branch_id) AS reads
FROM branch_ancestor a
JOIN v_branch v        ON v.branch_id = a.ancestor_branch_id
WHERE a.branch_id = COALESCE(
    (SELECT branch_id FROM v_stmt WHERE stmt_id = :stmt_id),
    (SELECT enclosing_branch_id FROM v_call_site WHERE call_site_id = :call_site_id)
)
ORDER BY v.depth;
