"""
Test del dashboard con AppTest: lo abre con datos generados por el flujo real (modelos falsos)
y comprueba que todas las pestañas se dibujan sin errores.
"""

from streamlit.testing.v1 import AppTest

from config.settings import BASE_DIR
from tests.test_metricas import datos          # noqa: F401  (fixture con evaluaciones y una confirmación)


def abrir_dashboard():
    app = AppTest.from_file(str(BASE_DIR / "pages" / "1_Dashboard.py"), default_timeout=30)
    app.run()
    return app


def test_dashboard_sin_datos():
    app = abrir_dashboard()
    assert not app.exception
    assert "Todavía no hay eventos registrados." in [i.value for i in app.sidebar.info]


def test_dashboard_con_datos(datos):
    app = abrir_dashboard()
    assert not app.exception
    assert app.title[0].value == "Observabilidad del agente"
    assert len(app.metric) >= 6                     # las tarjetas de arriba
    assert len(app.tabs) == 8
    assert app.selectbox[0].label == "Traza"         # explorador de trazas con al menos una traza