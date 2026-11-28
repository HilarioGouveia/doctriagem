ALTER TABLE doctriagem.documentos ADD COLUMN canal_origem text
    CHECK (btrim(canal_origem) <> '' AND char_length(canal_origem) <= 100);
