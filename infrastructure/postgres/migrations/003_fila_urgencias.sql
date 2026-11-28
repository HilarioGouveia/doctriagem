CREATE INDEX execucoes_urgencias_idx ON doctriagem.execucoes (criada_em DESC, id DESC)
WHERE (resultado @> '{"alta_prioridade":true}'::jsonb
       OR resultado @> '{"revisao_humana":{"decisao":"aprovar","destino":"Fila_Emergencia_Medica"}}'::jsonb)
  AND (resultado #>> '{revisao_humana,decisao}') IS DISTINCT FROM 'rejeitar';
