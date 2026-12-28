-- Subroutine objects are shared by all expansions of the subroutine.
SELECT net_id
FROM v_net
WHERE symbol_role IN ('subroutine_formal', 'subroutine_local', 'subroutine_return')
