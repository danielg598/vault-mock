"""
Demo standalone del contract `fraud_guard` — Etapa 7 de handoff.md en
credit-orchestrator ("prueba de que el motor es genérico").

No es un endpoint nuevo ni toca `app/`: dispara 4 escenarios contra el
endpoint YA EXISTENTE `/v1/smart-contracts/validate`, cambiando solo
`product_id` a "fraud_guard" — exactamente el punto a demostrar ante el
jurado ("el mismo mecanismo, otro producto, cero cambios en la plomería").

Uso:
    python scripts/demo_fraud_guard.py
    (o con vault-mock corriendo en otro host/puerto)
    VAULT_URL=http://localhost:9000 python scripts/demo_fraud_guard.py

Solo usa la librería estándar — no depende de qué esté instalado en el venv.
"""
import json
import os
import sys
import urllib.request

# La consola de Windows por defecto no es UTF-8 — sin esto, las tildes salen
# mal en vivo durante la demo (cosmético, pero se nota frente al jurado).
if sys.stdout.encoding is None or sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

VAULT_URL = os.environ.get("VAULT_URL", "http://localhost:9000")
AUTH_TOKEN = os.environ.get("VAULT_AUTH_TOKEN", "mock-dev-token")

ESCENARIOS = [
    (
        "Transacción normal",
        {"posting_amount": "200000", "avg_historical_amount": "250000",
         "merchant_category_code": "5411", "postings_ultimas_24h": "2"},
        True,
    ),
    (
        "Anomalía de monto (25x el promedio histórico)",
        {"posting_amount": "5000000", "avg_historical_amount": "200000",
         "merchant_category_code": "5411", "postings_ultimas_24h": "1"},
        False,
    ),
    (
        "Comercio de alto riesgo (MCC 7995 - apuestas)",
        {"posting_amount": "100000", "avg_historical_amount": "150000",
         "merchant_category_code": "7995", "postings_ultimas_24h": "1"},
        False,
    ),
    (
        "Velocidad anómala (12 transacciones en 24h)",
        {"posting_amount": "80000", "avg_historical_amount": "90000",
         "merchant_category_code": "5411", "postings_ultimas_24h": "12"},
        False,
    ),
]


def validar(instance_param_vals: dict) -> dict:
    body = json.dumps({
        "product_id": "fraud_guard",
        "instance_param_vals": instance_param_vals,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{VAULT_URL}/v1/smart-contracts/validate",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "X-Auth-Token": AUTH_TOKEN},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.load(resp)


def main() -> None:
    print(f"Fraud Guard demo — contra {VAULT_URL} (product_id=fraud_guard)\n")
    ok_total = True
    for nombre, params, esperado_accepted in ESCENARIOS:
        resultado = validar(params)
        accepted = resultado["accepted"]
        ok = accepted == esperado_accepted
        ok_total &= ok
        estado = "ACEPTADA" if accepted else f"RECHAZADA ({resultado['reason_code']})"
        marca = "OK " if ok else "FALLO"
        print(f"[{marca}] {nombre}")
        print(f"       -> {estado}")
        if resultado.get("reason"):
            print(f"       -> {resultado['reason']}")
        print()
    print("Todos los escenarios se comportaron como se esperaba." if ok_total
          else "Al menos un escenario no dio el resultado esperado — revisar.")


if __name__ == "__main__":
    main()
