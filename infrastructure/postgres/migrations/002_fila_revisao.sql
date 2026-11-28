CREATE INDEX execucoes_revisao_idx ON doctriagem.execucoes (
    (coalesce(resultado->'alta_prioridade' = 'true'::jsonb, false)) DESC, criada_em, id
)
WHERE estado = 'aguardando_revisao';
