"""Indicadores gerenciais da triagem documental."""
from presentation.web.components.layout import cabecalho
from presentation.web.views.indicadores import exibir_indicadores


cabecalho("Dashboard", "Acompanhe volumes, tempos, encaminhamentos e revisões da triagem.", "Gerencial")
exibir_indicadores()
