ALTER TABLE doctriagem.execucoes
    ADD COLUMN reprocessamento_de uuid UNIQUE REFERENCES doctriagem.execucoes (id),
    ADD CONSTRAINT execucao_nao_reprocessa_a_si CHECK (reprocessamento_de <> id);
