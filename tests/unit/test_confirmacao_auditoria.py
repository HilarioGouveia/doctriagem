from copy import deepcopy
from unittest.mock import patch

from streamlit.testing.v1 import AppTest


DOCUMENTO = {
    "documento_id": "DOC-TESTE", "execucao_id": "exec-1",
    "dados_extraidos": {"paciente": {"nome": "Paciente A"}, "medico_solicitante": {"crm": "123-SP"}},
    "armazenamento_oci": {"caminho_objeto": "auditoria_humana/teste.json"},
}


def iniciar():
    return AppTest.from_string('''
from presentation.web.views.auditoria import renderizar_painel_auditoria
renderizar_painel_auditoria()
''', default_timeout=30).run()


def botao(app, rotulo):
    return next(b for b in app.button if b.label == rotulo)


def preparar(app, decisao="Aprovar e encaminhar"):
    app.text_input[0].set_value("Paciente conferido")
    app.text_area[0].set_value("Conferido com original.")
    botao(app, decisao).click().run()
    assert not app.exception


def test_aprovacao_so_envia_apos_confirmacao_com_resumo_das_alteracoes():
    fila = [deepcopy(DOCUMENTO)]
    with patch("presentation.web.api_client.consultar", side_effect=lambda caminho: fila), patch("presentation.web.api_client.enviar") as enviar:
        app = iniciar()
        preparar(app)
        enviar.assert_not_called()
        assert app.dataframe[0].value.iloc[0]["Registrado"] == "Paciente A"
        assert app.dataframe[0].value.iloc[0]["Proposto"] == "Paciente conferido"
        def salvar(*args):
            fila.clear()
            return {"caminho_novo_oci": "processados/teste.json"}
        enviar.side_effect = salvar
        botao(app, "Confirmar e salvar decisão").click().run()
        assert not app.exception
        enviar.assert_called_once()
        assert enviar.call_args.args[1]["campos_revisados"]["paciente_nome"] == "Paciente conferido"
        assert enviar.call_args.args[1]["decisao"] == "aprovar"


def test_cancelar_rejeicao_nao_envia_e_preserva_edicao():
    with patch("presentation.web.api_client.consultar", return_value=[DOCUMENTO]), patch("presentation.web.api_client.enviar") as enviar:
        app = iniciar()
        preparar(app, "Rejeitar documento")
        botao(app, "Cancelar confirmação").click().run()
        assert not app.exception
        enviar.assert_not_called()
        assert app.text_input[0].value == "Paciente conferido"
        assert not any(b.label == "Confirmar e salvar decisão" for b in app.button)


def test_atualizacao_da_pendencia_invalida_confirmacao():
    fila = [deepcopy(DOCUMENTO)]
    with patch("presentation.web.api_client.consultar", side_effect=lambda caminho: fila), patch("presentation.web.api_client.enviar") as enviar:
        app = iniciar()
        preparar(app)
        fila[0]["execucao_id"] = "exec-2"
        app.run()
        assert not app.exception
        assert not any(b.label == "Confirmar e salvar decisão" for b in app.button)
        enviar.assert_not_called()



def test_formulario_assincrono_fiscal_envia_total_em_centavos():
    script = """
from presentation.web.views.auditoria_assincrona import registrar_decisao
registrar_decisao("exec-fiscal", {
    "campos_extraidos": {
        "numero_nota": "002", "cnpj_emitente": "00000001000136", "valor_total_centavos": 12000,
    },
}, True, "fiscal", "1")
"""
    with patch("presentation.web.api_client.enviar_ingestao") as enviar:
        app = AppTest.from_string(script, default_timeout=30).run()
        assert not app.exception
        assert app.number_input[0].label == "Total da nota (R$)"
        assert app.number_input[0].value == 120.0
        app.number_input[0].set_value(0.0)
        app.text_area[0].set_value("Total conferido.")
        app.checkbox[0].check()
        botao(app, "Registrar aprovação").click().run()
        assert not app.exception
        enviar.assert_called_once_with("execucoes/exec-fiscal/revisao", json={
            "decisao": "aprovar", "parecer": "Total conferido.", "destino": "Conferencia_Fiscal",
            "campos_revisados": {
                "numero_nota": "002", "cnpj_emitente": "00000001000136", "valor_total_centavos": 0,
            },
        })
