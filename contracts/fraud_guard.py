"""
Fraud Guard — Smart Contract estilo Thought Machine Vault Core, aplicado a
DETECCIÓN DE FRAUDE TRANSACCIONAL en vez de originación de crédito.

Por qué existe este archivo (handoff.md en credit-orchestrator, sección 5 y
Etapa 7): el motor construido para crédito — Smart Contract como guardrail +
modelo/reglas que deciden + explicación anclada a factores reales — no tiene
nada específico de "aprobar un préstamo". Es un motor de decisión genérico
para cualquier punto del core bancario donde hoy hay una regla fija y en
realidad debería haber juicio contextual explicable. Este contract es la
prueba en código de esa afirmación, no solo en discurso: aplica el MISMO
mecanismo (`contract_loader.py`, `pre_posting_code`, `Rejected`) a un dominio
de datos distinto (movimientos/`postings`, no apertura de cuenta) sin tocar
una sola línea de `app/` — exactamente la frase textual de este repo:
"Adding a new product means adding a new contracts/<product_id>.py file —
no changes needed anywhere in app/".

Se activa en un solo momento del ciclo de vida:

  pre_posting_code → valida CADA movimiento propuesto contra límites de
  comportamiento de la cuenta y patrones conocidos de fraude — no valida
  elegibilidad de un solicitante, valida una transacción ya en curso.

Parámetros de instancia (uno por transacción evaluada, análogos a como
personal_loan_ai recibe principal/risk_score/customer_age por préstamo):
  - posting_amount          : monto de la transacción propuesta, COP
  - avg_historical_amount   : promedio histórico de transacciones de esa
                               cuenta (en Vault real se derivaría de
                               get_balance_timeseries()/postings pasados;
                               en el mock, igual que el resto de este repo,
                               se recibe como parámetro opaco — el contract
                               no consulta el store directamente, ver
                               vault_sdk.py)
  - merchant_category_code  : código MCC del comercio/canal de la transacción
  - postings_ultimas_24h    : conteo de transacciones de la cuenta en las
                               últimas 24 horas (señal de velocidad)

Parámetros de producto (template level):
  - denomination              : COP
  - max_multiple_of_average   : múltiplo del promedio histórico que dispara
                                 revisión (default: 5x — un monto 5 veces
                                 mayor al comportamiento habitual de la
                                 cuenta es la señal clásica de tarjeta/cuenta
                                 comprometida)
  - max_postings_per_day       : límite de transacciones/día antes de
                                 marcar velocidad anómala (default: 10)

NOTA sobre el paralelismo con personal_loan_ai.py: allá las reglas de
elegibilidad (edad, monto, horizonte) son el guardrail de PRODUCTO, y el
riesgo real lo decide un modelo aparte (credit-ai-service). Acá el patrón es
más simple a propósito para la prueba de concepto — el propio Smart
Contract es el guardrail Y la fuente de la señal de riesgo (no hay un
"fraud-ai-service" separado, sería sobre-ingeniería para esta demo) — pero
la arquitectura (contract_loader + vault_sdk + endpoint genérico) es
IDÉNTICA, cero cambios. Extender esto a un modelo de fraude calibrado
aparte, si algún día hace falta, seguiría el mismo patrón que credit-ai-service
ya demuestra con crédito.
"""

api = "3.0.0"
version = "1.0.0"
display_name = "Fraud Guard"
summary = "Guardrail de fraude transaccional sobre postings"
tside = "LIABILITY"                     # cuenta transaccional = pasivo para el banco
supported_denominations = ["COP"]

# Códigos MCC (Merchant Category Code) asociados con mayor riesgo de fraude
# en controles AML/fraude reales (apuestas, retiro de efectivo, casas de
# empeño, envío de dinero) — no es una lista inventada para la demo, son
# categorías que la industria de tarjetas ya trata como de mayor escrutinio.
MERCHANT_CATEGORIES_ALTO_RIESGO = {
    7995: "Apuestas / juegos de azar",
    6011: "Retiro de efectivo en cajero (fuera de red)",
    5933: "Casas de empeño",
    4829: "Giros / envío de dinero",
}

#  DEFINICIÓN DE PARÁMETROS

parameters = [
    # Template-level: iguales para todas las cuentas de este producto
    {
        "name": "denomination", "level": "TEMPLATE",
        "shape": "DenominationShape", "default_value": "COP",
    },
    {
        "name": "max_multiple_of_average", "level": "TEMPLATE",
        "shape": "NumberShape", "min_value": 2, "max_value": 50,
        "default_value": 5,
        "description": (
            "Múltiplo del promedio histórico de la cuenta que dispara "
            "rechazo por anomalía de monto."
        ),
    },
    {
        "name": "max_postings_per_day", "level": "TEMPLATE",
        "shape": "NumberShape", "min_value": 1, "max_value": 100,
        "default_value": 10,
        "description": "Transacciones/día antes de marcar velocidad anómala.",
    },

    # Instance-level: únicos por cada transacción evaluada
    {
        "name": "posting_amount", "level": "INSTANCE",
        "shape": "NumberShape", "min_value": 0,
        "description": "Monto de la transacción propuesta",
    },
    {
        "name": "avg_historical_amount", "level": "INSTANCE",
        "shape": "NumberShape", "min_value": 0, "default_value": 0,
        "description": "Promedio histórico de transacciones de la cuenta",
    },
    {
        "name": "merchant_category_code", "level": "INSTANCE",
        "shape": "NumberShape", "default_value": 0,
        "description": "Código MCC del comercio/canal de la transacción",
    },
    {
        "name": "postings_ultimas_24h", "level": "INSTANCE",
        "shape": "NumberShape", "min_value": 0, "default_value": 0,
        "description": "Conteo de transacciones de la cuenta en las últimas 24h",
    },
]


#  HOOK: pre_posting_code — validación de CADA transacción propuesta
# Se invoca antes de aceptar el posting. Si lanza Rejected(...), la
# transacción se anula y no queda rastro en el ledger — mismo contrato de
# comportamiento que personal_loan_ai.py, aplicado a otro momento del
# ciclo de vida de una cuenta.

def pre_posting_code(postings, effective_date):
    """Guardrail de fraude transaccional — no juzga elegibilidad de un
    solicitante (eso es personal_loan_ai.py), juzga si UN MOVIMIENTO
    puntual sobre una cuenta ya abierta se comporta de forma anómala."""

    monto        = vault.get_parameter_timeseries(name="posting_amount").latest()
    promedio     = vault.get_parameter_timeseries(name="avg_historical_amount").latest()
    multiplo_max = vault.get_parameter_timeseries(name="max_multiple_of_average").latest()
    mcc          = vault.get_parameter_timeseries(name="merchant_category_code").latest()
    conteo_24h   = vault.get_parameter_timeseries(name="postings_ultimas_24h").latest()
    max_diarias  = vault.get_parameter_timeseries(name="max_postings_per_day").latest()

    # --- Regla 1: anomalía de monto frente al comportamiento histórico ---
    # Sin promedio histórico (cuenta nueva, promedio=0) no hay base de
    # comparación — no rechazamos por falta de dato, igual que el buró
    # "no disponible" nunca bloquea en el flujo de crédito.
    if promedio > 0 and monto > promedio * multiplo_max:
        raise Rejected(
            f"Monto {monto:,.0f} supera {multiplo_max}x el promedio histórico "
            f"de la cuenta ({promedio:,.0f})",
            reason_code="FRAUD_AMOUNT_ANOMALY",
        )

    # --- Regla 2: categoría de comercio de alto riesgo conocida ---
    if mcc in MERCHANT_CATEGORIES_ALTO_RIESGO:
        raise Rejected(
            f"Categoría de comercio {mcc} clasificada de alto riesgo "
            f"({MERCHANT_CATEGORIES_ALTO_RIESGO[mcc]})",
            reason_code="FRAUD_SUSPICIOUS_MERCHANT",
        )

    # --- Regla 3: velocidad — demasiadas transacciones en 24h ---
    if conteo_24h >= max_diarias:
        raise Rejected(
            f"{conteo_24h} transacciones en las últimas 24h, excede el "
            f"límite de {max_diarias}",
            reason_code="FRAUD_VELOCITY_ANOMALY",
        )

    # Si llegamos aquí, la transacción pasa los tres guardrails de
    # comportamiento. Vault procede a instruir el posting.
