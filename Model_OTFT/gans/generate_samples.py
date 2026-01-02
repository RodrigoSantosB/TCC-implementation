import os
import numpy as np
import pandas as pd

# -----------------------
# Funções auxiliares
# -----------------------

def gerar_curva_saida(tipo, vd, n_pontos=200):
    """
    Gera curva de saída Id vs Vd para um Vg fixo.
    """
    Vd = np.linspace(0, abs(vd), n_pontos)
    Vg = np.random.uniform(10, 50) * (-1 if tipo == 'p' else 1)

    mu = np.random.uniform(0.1, 3) * 1e-3      # mobilidade efetiva
    Cox = 10e-9                                 # capacitância equivalente
    W = np.random.uniform(500e-6, 2000e-6)      # largura
    L = np.random.uniform(20e-6, 80e-6)         # comprimento
    Vth = np.random.uniform(1, 5) * (-1 if tipo == 'p' else 1)

    Id = mu * Cox * W / L * ((Vg - Vth) * Vd - 0.5 * Vd**2)
    Id[Id < 0] = 0

    # ruído
    Id = Id * (1 + np.random.normal(0, 0.03, size=n_pontos))

    df = pd.DataFrame({"Vd": Vd, "Id": Id})
    return df


def gerar_curva_transferencia(tipo, vg, n_pontos=200):
    """
    Gera curva de transferência Id vs Vg para Vd fixo.
    """
    Vg = np.linspace(0, abs(vg), n_pontos)
    Vd = np.random.uniform(20, 50) * (-1 if tipo == 'p' else 1)

    mu = np.random.uniform(0.1, 3) * 1e-3
    Cox = 10e-9
    W = np.random.uniform(500e-6, 2000e-6)
    L = np.random.uniform(20e-6, 80e-6)
    Vth = np.random.uniform(1, 5) * (-1 if tipo == 'p' else 1)

    Id = mu * Cox * W / L * (Vg - Vth) * Vd
    Id[Id < 0] = 0

    # ruído
    Id = Id * (1 + np.random.normal(0, 0.03, size=n_pontos))

    df = pd.DataFrame({"Vg": Vg, "Id": Id})
    return df


# ----------------------------------------
# Gerador principal de dataset sintético
# ----------------------------------------
def gerar_dataset_sintetico(base_path="dados_sinteticos"):
    os.makedirs(base_path, exist_ok=True)

    config = {
        "tipo n": {
            "output": [30, 40, 50],
            "transfer": [2]
        },
        "tipo p": {
            "output": [30, 40, 50],
            "transfer": [2, 50]
        }
    }

    for tipo, tensoes in config.items():
        path_tipo = os.path.join(base_path, tipo)
        os.makedirs(path_tipo, exist_ok=True)

        # Curvas de saída
        for vd in tensoes["output"]:
            df = gerar_curva_saida(tipo=tipo[-1], vd=vd)
            filename = os.path.join(path_tipo, f"output-{vd}V.csv")
            df.to_csv(filename, index=False)

        # Curvas de transferência
        for vg in tensoes["transfer"]:
            df = gerar_curva_transferencia(tipo=tipo[-1], vg=vg)
            filename = os.path.join(path_tipo, f"transfer-{vg}V.csv")
            df.to_csv(filename, index=False)

    print(f"Dataset gerado em: {base_path}")


# ----------------------------------------
# Execução
# ----------------------------------------
gerar_dataset_sintetico()
