-- trace: every recorded driving arc of one net, one row each, presented
-- traversal-oriented (near = the traced net, far = the other endpoint).
-- :ctl = 1 includes control (gating) arcs; 0 leaves them out.
SELECT v.signal_net_id AS net_id,
       v.signal_lo AS near_lo, v.signal_hi AS near_hi,
       v.driver_net_id AS far_net_id,
       v.driver_ref AS far_ref,
       v.driver_lo AS far_lo, v.driver_hi AS far_hi,
       v.map_kind,
       v.driver_kind AS kind,
       d.dep_kind AS dep_kind,
       CASE WHEN v.driver_kind = 'constant' THEN COALESCE(
           (SELECT const_value FROM v_net_dep WHERE dep_id = v.dep_id),
           (SELECT const_value FROM v_net_conn WHERE conn_id = v.conn_id)
       ) END AS const_value,
       v.dep_id, v.conn_id, v.stmt_id, v.prim_id, v.term_id,
       v.call_site_id, v.file_path, v.src_path, v.src_line, v.src_col
FROM v_driver v
-- dep_kind describes the dependency even when driver_kind classifies its value.
LEFT JOIN net_dep d ON d.id = v.dep_id
WHERE v.signal_net_id = :net_id
  AND (:ctl = 1 OR v.driver_kind <> 'control')
