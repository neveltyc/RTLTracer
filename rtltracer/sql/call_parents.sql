-- A binding without a caller statement still inherits its call's branch.
SELECT c.call_site_id, c.parent_call_site_id,
       EXISTS (
           SELECT 1
           FROM branch_ancestor a
           JOIN v_branch b ON b.branch_id = a.ancestor_branch_id
           WHERE a.branch_id = c.enclosing_branch_id AND b.static_taken = 0
       ) AS unreachable
FROM v_call_site c
