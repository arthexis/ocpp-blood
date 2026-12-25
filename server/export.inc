// One statement gives the cursor, observations and current projections a shared snapshot.
R"SQL(
WITH page AS MATERIALIZED (
 SELECT * FROM events WHERE id>?1 ORDER BY id LIMIT ?2
), entries AS (
 SELECT e.id,e.charger_id,e.transaction_id,e.payload_json->>'connectorId' AS connector,
        m.key AS idx,m.value->>'timestamp' AS stamp,s.value AS reading
 FROM page e,json_each(e.payload_json,'$.meterValue') m,json_each(m.value,'$.sampledValue') s
 WHERE e.action='MeterValues'
), readings AS (
 SELECT *,coalesce(reading->>'measurand','Energy.Active.Import.Register') AS name,
        coalesce(reading->>'unit','Wh') AS unit,trim(reading->>'value') AS raw
 FROM entries WHERE reading->>'phase' IS NULL AND coalesce(reading->>'format','Raw')='Raw'
), samples AS (
 SELECT id,charger_id,transaction_id,connector,idx,stamp,
  max(CASE WHEN name='Energy.Active.Import.Register' AND unit IN ('Wh','kWh')
      THEN raw * CASE unit WHEN 'kWh' THEN 1000.0 ELSE 1.0 END END) AS wh,
  max(CASE WHEN name='Power.Active.Import' AND unit IN ('W','kW')
      THEN raw * CASE unit WHEN 'kW' THEN 1000.0 ELSE 1.0 END END) AS watts
 FROM readings
 WHERE CASE WHEN json_valid(raw) THEN json_type(raw) IN ('real','integer')
       AND abs(CAST(raw AS REAL))<1e300 ELSE 0 END
 GROUP BY id,idx
), boundary AS (SELECT coalesce(max(id),?1) AS last FROM page)
SELECT json_object('schema','ocpp-csms/export/v1','data',json_object(
 'source_id',(SELECT source FROM identity),
 'exported_at',strftime('%Y-%m-%dT%H:%M:%fZ','now'),
 'cursor',json_object('after',?1,'next',last,'more',json(CASE WHEN EXISTS(
   SELECT 1 FROM events WHERE id>last) THEN 'true' ELSE 'false' END)),
 'status',json_object(),'configuration_snapshots',json_array(),
 'events',json((SELECT json_group_array(json_object(
   'id',id,'at',received_at,'charger_id',charger_id,'session_id',session_id,
   'direction','in','kind','CALL','action',action,'transaction_id',nullif(transaction_id,0),
   'unique_id',unique_id)) FROM (SELECT * FROM page ORDER BY id))),
 'energy',json((SELECT json_group_array(json_object(
   'source_event_id',id,'sample_index',idx,'at',stamp,'charger_id',charger_id,
   'connector_id',connector,'transaction_id',transaction_id,'energy_wh',wh,'power_w',watts))
   FROM samples WHERE wh IS NOT NULL OR watts IS NOT NULL)),
 'transactions',json((SELECT json_group_array(json_object(
   'id',transaction_id,'charger_id',charger_id,'connector_id',connector_id,
   'started_at',started_at,'stopped_at',stopped_at,'last_activity_at',last_activity_at,
   'start_received_at',start_received_at,'stop_received_at',stop_received_at,
   'state',state,'meter_start_wh',meter_start,'meter_stop_wh',meter_stop,
   'energy_wh',CASE WHEN meter_stop>=meter_start THEN meter_stop-meter_start END))
   FROM transactions t WHERE t.transaction_id IN
     (SELECT transaction_id FROM page) AND EXISTS (SELECT 1 FROM page p WHERE p.transaction_id=t.transaction_id AND p.charger_id=t.charger_id)))
)) FROM boundary WHERE ?1=0 OR EXISTS(SELECT 1 FROM events WHERE id=?1)
)SQL"
