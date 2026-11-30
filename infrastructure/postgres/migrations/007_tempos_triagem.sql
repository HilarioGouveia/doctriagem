ALTER TABLE doctriagem.execucoes
    ADD COLUMN analise_iniciada_em timestamptz,
    ADD COLUMN triagem_finalizada_em timestamptz,
    ADD COLUMN revisao_concluida_em timestamptz;

CREATE INDEX execucoes_triagem_finalizada_idx ON doctriagem.execucoes (triagem_finalizada_em)
    WHERE triagem_finalizada_em IS NOT NULL;
CREATE INDEX execucoes_revisao_concluida_idx ON doctriagem.execucoes (revisao_concluida_em)
    WHERE revisao_concluida_em IS NOT NULL;
