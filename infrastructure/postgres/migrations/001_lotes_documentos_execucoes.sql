CREATE TABLE doctriagem.lotes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    criado_em timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE doctriagem.documentos (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    lote_id uuid REFERENCES doctriagem.lotes (id),
    criado_em timestamptz NOT NULL DEFAULT now(),
    nome_arquivo text NOT NULL CHECK (btrim(nome_arquivo) <> ''),
    tipo_midia text NOT NULL CHECK (btrim(tipo_midia) <> ''),
    chave_original text NOT NULL UNIQUE CHECK (btrim(chave_original) <> '')
);

CREATE INDEX documentos_lote_idx ON doctriagem.documentos (lote_id, criado_em);

CREATE TABLE doctriagem.execucoes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    documento_id uuid NOT NULL REFERENCES doctriagem.documentos (id),
    perfil text NOT NULL CHECK (btrim(perfil) <> ''),
    versao_perfil text NOT NULL CHECK (btrim(versao_perfil) <> ''),
    classe_atendimento text NOT NULL CHECK (classe_atendimento IN ('interativa', 'lote')),
    estado text NOT NULL DEFAULT 'pendente'
        CHECK (estado IN ('pendente', 'processando', 'aguardando_revisao', 'concluida', 'falhou')),
    criada_em timestamptz NOT NULL DEFAULT now(),
    disponivel_em timestamptz NOT NULL DEFAULT now(),
    tentativas integer NOT NULL DEFAULT 0 CHECK (tentativas >= 0),
    reserva_id uuid,
    reserva_expira_em timestamptz,
    resultado jsonb CHECK (jsonb_typeof(resultado) = 'object'),
    erro jsonb CHECK (jsonb_typeof(erro) = 'object'),
    CHECK ((estado = 'processando') = (reserva_id IS NOT NULL)),
    CHECK ((reserva_id IS NULL) = (reserva_expira_em IS NULL))
);

CREATE INDEX execucoes_documento_idx ON doctriagem.execucoes (documento_id, criada_em DESC);
CREATE INDEX execucoes_pendentes_idx
    ON doctriagem.execucoes (classe_atendimento, disponivel_em, criada_em, id)
    WHERE estado = 'pendente';
CREATE INDEX execucoes_reserva_idx
    ON doctriagem.execucoes (reserva_expira_em)
    WHERE estado = 'processando';
