-- ============================================================
-- MIGRAÇÃO 004 — progresso do jogo por conta (campanha, conquistas e save)
-- Rode UMA vez no Supabase: SQL Editor > New query > cole e execute.
-- Pode rodar de novo sem problema (só cria o que ainda não existe).
--
-- • progresso_jogo.fase_maxima: maior fase LIBERADA na campanha (1 a 21).
--     1 = só a Fase 1 de 1600; 6 = já pode entrar em 1700; 21 = terminou o jogo.
--     (A coluna usuario.fase_jogo continua sendo a fase do site, de 1 a 5.)
-- • progresso_jogo.conquistas: {"id_da_conquista": "data em que conseguiu", ...}
-- • progresso_jogo.dados: o "save" do jogo (moedas, skins, diário, contadores).
-- • usuario.jogo_liberado: conta com o jogo inteiro liberado (fases, skins,
--     diário e conquistas), sem precisar seguir a campanha. O administrador
--     liga/desliga no painel. O login do administrador principal já vem liberado.
-- ============================================================

ALTER TABLE public.usuario ADD COLUMN IF NOT EXISTS jogo_liberado BOOLEAN NOT NULL DEFAULT FALSE;

CREATE TABLE IF NOT EXISTS public.progresso_jogo (
    usuario_id BIGINT PRIMARY KEY REFERENCES public.usuario(id) ON DELETE CASCADE,
    fase_maxima INT NOT NULL DEFAULT 1 CHECK (fase_maxima BETWEEN 1 AND 21),
    conquistas JSONB NOT NULL DEFAULT '{}'::jsonb,
    dados JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE public.progresso_jogo ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS "Permitir tudo na tabela progresso_jogo" ON public.progresso_jogo;
CREATE POLICY "Permitir tudo na tabela progresso_jogo" ON public.progresso_jogo FOR ALL USING (true) WITH CHECK (true);
