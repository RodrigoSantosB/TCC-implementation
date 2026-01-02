"""
Treino exclusivamente com dados reais medidos para prever parâmetros do modelo físico usando MLP.

Diretrizes atendidas:
- Usa somente MLP (sem geração de dados sintéticos, sem otimização clássica/minimize).
- Lê dados reais de tensão/corrente via ReadData (com fallback simples para CSVs do diretório).
- Pipeline modular com funções para: carregamento, pré-processamento (extração de features), treino, avaliação e previsão.
- Configurações separadas da lógica de execução via argumentos de CLI e estrutura clara.
- Mantém compatibilidade com nomes e convenções do projeto (Vv, Id, inputs/, modules_otft etc.).

Como usar:
  - python mlp_predict_params_real.py --inputs-dir inputs --print-report
  - python mlp_predict_params_real.py --json-paths inputs/inputs_fig_ab.json inputs/inputs_fig_cd.json --hidden 128 64 --print-report
  - python mlp_predict_params_real.py --predict-json inputs/inputs_experiments.json --print-report
"""

import os
import sys
import json
import argparse
from typing import List, Tuple, Dict, Optional

import numpy as np
from sklearn.neural_network import MLPRegressor
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import r2_score
import joblib


# Imports do projeto com fallback
try:
    from modules_otft._read_data import ReadData
except Exception:
    ReadData = None


PARAM_ORDER = ['VTHO', 'DELTA', 'N', 'L', 'LAMBDA', 'VGCRIT', 'JTH', 'RS']


def list_jsons_in_dir(inputs_dir: str) -> List[str]:
    """Lista arquivos .json em inputs_dir."""
    paths = []
    for fname in os.listdir(inputs_dir):
        if fname.lower().endswith('.json'):
            paths.append(os.path.join(inputs_dir, fname))
    return sorted(paths)


def load_json_blocks(json_path: str) -> List[Dict]:
    with open(json_path, 'r', encoding='utf-8') as f:
        blocks = json.load(f)
    if not isinstance(blocks, list):
        raise ValueError(f'JSON {json_path} não está no formato esperado (lista de blocos).')
    return blocks


def extract_params_from_block(block_params: Dict) -> Optional[np.ndarray]:
    """Extrai vetor de parâmetros na ordem padronizada, se disponível."""
    loaded = block_params.get('loaded_parameters')
    if not isinstance(loaded, dict):
        return None
    try:
        vec = np.array([loaded[k] for k in PARAM_ORDER], dtype=float)
        return vec
    except Exception:
        return None


def read_measured_data_from_json(json_path: str):
    """Lê dados medidos (Vv, Id) e parâmetros (se disponíveis) a partir de um JSON do projeto.
    Preferência por ReadData; fallback CSVs no diretório.
    Retorna: Vv (2D), Id (2D), params (1D ou None), metadados.
    """
    blocks = load_json_blocks(json_path)
    b0 = blocks[0]
    b1 = blocks[1] if len(blocks) > 1 else {}

    directory = b0.get('path')
    type_read_data_exp = b0.get('type_read_data_exp', 'read original data')
    type_curve_plot = b0.get('type_curve_plot', 'linear')
    current_typic = b0.get('current_typic', 'A')
    scale_tr = b0.get('experimental_data_scale_transfer', 'A')
    scale_out = b0.get('experimental_data_scale_output', 'A')
    loaded_voltages = b0.get('loaded_voltages', '')

    # Parâmetros do bloco
    params_vec = extract_params_from_block(b1)

    # Converte lista de tensões (se houver)
    if isinstance(loaded_voltages, str):
        tension_list = [float(x.strip()) for x in loaded_voltages.split(',') if x.strip()]
    elif isinstance(loaded_voltages, list):
        tension_list = [float(x) for x in loaded_voltages]
    else:
        tension_list = []

    if ReadData is not None:
        rd = ReadData()
        path_voltages = rd.read_files_experimental(directory=directory, list_tension=tension_list)
        Vv, Id, input_voltage, n_points, count_transfer, count_output = rd.load_data(
            type_read_data_exp, path_voltages, current_typic, scale_tr, scale_out, type_curve_plot
        )
    else:
        # Fallback: ler CSVs do diretório
        import re
        import pandas as pd
        files = os.listdir(directory)
        transfer_files = sorted([f for f in files if re.match(r"transfer-\d+V\.csv", f)], key=lambda f: int(re.findall(r"\d+", f)[0]))
        output_files = sorted([f for f in files if re.match(r"output-\d+V\.csv", f)], key=lambda f: int(re.findall(r"\d+", f)[0]))
        selected = transfer_files + output_files
        dfs = []
        for fname in selected:
            df = pd.read_csv(os.path.join(directory, fname))
            dfs.append(df)
        # Uniformiza número de pontos usando mínimo (sem interpolação, sem geração artificial)
        min_len = min(len(df) for df in dfs)
        V_cols = []
        I_cols = []
        for df in dfs:
            V_cols.append(df.iloc[:min_len, 0].to_numpy())
            I_cols.append(df.iloc[:min_len, 1].to_numpy())
        Vv = np.column_stack(V_cols)
        Id = np.column_stack(I_cols)

    meta = {
        'json_path': json_path,
        'type_curve_plot': type_curve_plot,
        'directory': directory,
        'loaded_voltages': tension_list,
    }
    return Vv, Id, params_vec, meta


def compute_features(Vv: np.ndarray, Id: np.ndarray, include_v: bool = True) -> np.ndarray:
    """Extrai features fixas a partir de dados medidos, sem sintetização.
    - Flatten Vv e Id.
    - Quantis e estatísticas simples.
    - Correlação V-Id.
    Retorna vetor 1D de tamanho fixo.
    """
    V = np.ravel(Vv).astype(float)
    I = np.ravel(Id).astype(float)
    feats = []

    # Estatísticas de corrente
    feats.extend([
        np.mean(I), np.std(I), np.min(I), np.max(I),
        np.median(I), np.percentile(I, 25), np.percentile(I, 75),
    ])
    # Quantis de corrente (10 quantis)
    quantis_I = np.percentile(I, [0,10,20,30,40,50,60,70,80,90])
    feats.extend(list(quantis_I))

    # Correlação (protege contra std zero)
    if np.std(V) > 0 and np.std(I) > 0:
        corr = float(np.corrcoef(V, I)[0, 1])
    else:
        corr = 0.0
    feats.append(corr)

    if include_v:
        # Estatísticas da tensão
        feats.extend([
            np.mean(V), np.std(V), np.min(V), np.max(V), np.median(V)
        ])
        # Quantis de tensão (10 quantis)
        quantis_V = np.percentile(V, [0,10,20,30,40,50,60,70,80,90])
        feats.extend(list(quantis_V))

    return np.array(feats, dtype=float)


def build_dataset(json_paths: List[str], include_v: bool = True) -> Tuple[np.ndarray, np.ndarray, List[Dict]]:
    """Constroi X (features) e y (parâmetros) a partir de múltiplos JSONs com dados medidos reais.
    Ignora entradas sem parâmetros disponíveis.
    """
    X_list = []
    y_list = []
    metas = []
    for jp in json_paths:
        try:
            Vv, Id, params_vec, meta = read_measured_data_from_json(jp)
        except Exception as e:
            print(f'[AVISO] Falha ao ler {jp}: {e}')
            continue
        if params_vec is None:
            print(f'[AVISO] Sem parâmetros (loaded_parameters) em {jp}; ignorando este JSON.')
            continue
        x = compute_features(Vv, Id, include_v=include_v)
        X_list.append(x)
        y_list.append(params_vec)
        metas.append(meta)

    if not X_list:
        raise RuntimeError('Nenhuma amostra válida encontrada com parâmetros disponíveis. Verifique os JSONs em inputs/.')

    X = np.vstack(X_list)
    y = np.vstack(y_list)
    return X, y, metas


def train_mlp_params(X: np.ndarray, y: np.ndarray, hidden_layers: Tuple[int, ...], max_iter: int, seed: int) -> Tuple[MLPRegressor, StandardScaler, Optional[StandardScaler], Dict]:
    """Treina MLP para prever parâmetros a partir de features de dados reais."""
    scaler_X = StandardScaler()
    Xs = scaler_X.fit_transform(X)

    # Normaliza parâmetros para estabilidade
    scaler_y = StandardScaler()
    ys = scaler_y.fit_transform(y)

    X_train, X_test, y_train, y_test = train_test_split(Xs, ys, test_size=0.2, random_state=seed)

    mlp = MLPRegressor(
        hidden_layer_sizes=hidden_layers,
        activation='relu',
        solver='adam',
        learning_rate='adaptive',
        learning_rate_init=0.001,
        max_iter=max_iter,
        tol=1e-4,
        verbose=True,
        random_state=seed,
    )
    mlp.fit(X_train, y_train)

    # Métricas R² no espaço normalizado
    train_pred = mlp.predict(X_train)
    test_pred = mlp.predict(X_test)
    metrics = {
        'r2_train': float(r2_score(y_train, train_pred)),
        'r2_test': float(r2_score(y_test, test_pred)),
        'n_train': int(X_train.shape[0]),
        'n_test': int(X_test.shape[0]),
    }
    return mlp, scaler_X, scaler_y, metrics


def predict_params(mlp: MLPRegressor, scaler_X: StandardScaler, scaler_y: StandardScaler, Vv: np.ndarray, Id: np.ndarray, include_v: bool = True) -> np.ndarray:
    """Prevê parâmetros para um conjunto de dados medidos usando a MLP treinada."""
    x = compute_features(Vv, Id, include_v=include_v).reshape(1, -1)
    xs = scaler_X.transform(x)
    y_pred_norm = mlp.predict(xs)
    y_pred = scaler_y.inverse_transform(y_pred_norm)
    return y_pred.ravel()


def save_model(path: str, mlp: MLPRegressor, scaler_X: StandardScaler, scaler_y: StandardScaler):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    joblib.dump({'mlp': mlp, 'scaler_X': scaler_X, 'scaler_y': scaler_y, 'param_order': PARAM_ORDER}, path)
    print(f'[INFO] Modelo salvo em: {path}')


def load_model(path: str):
    data = joblib.load(path)
    return data['mlp'], data['scaler_X'], data['scaler_y'], data.get('param_order', PARAM_ORDER)


def main():
    parser = argparse.ArgumentParser(description='Prever parâmetros do modelo físico usando MLP treinada em dados reais medidos.')
    parser.add_argument('--inputs-dir', type=str, default=os.path.join('inputs'), help='Diretório com JSONs de entradas')
    parser.add_argument('--json-paths', nargs='*', default=None, help='Lista de JSONs específicos para treino')
    parser.add_argument('--include-v', action='store_true', help='Incluir tensões V nas features')
    parser.add_argument('--hidden', nargs='*', default=['128', '64'], help='Camadas ocultas do MLP, ex: 128 64')
    parser.add_argument('--max-iter', type=int, default=300)
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--model-path', type=str, default=os.path.join('models', 'mlp_model.pkl'))
    parser.add_argument('--print-report', action='store_true')
    parser.add_argument('--predict-json', type=str, default=None, help='JSON de um experimento para prever parâmetros com o modelo treinado')

    args = parser.parse_args()

    # Resolve lista de JSONs
    if args.json_paths:
        json_paths = args.json_paths
    else:
        json_paths = list_jsons_in_dir(args.inputs_dir)

    # Parse hidden layers
    def parse_hidden(vals: List[str]) -> Tuple[int, ...]:
        out = []
        for v in vals:
            if isinstance(v, int):
                out.append(v)
            else:
                v = str(v).strip()
                if not v:
                    continue
                if ',' in v:
                    out.extend(int(x.strip()) for x in v.split(',') if x.strip())
                else:
                    out.append(int(v))
        return tuple(out)

    hidden_layers = parse_hidden(args.hidden)

    # Constrói dataset de treino
    X, y, metas = build_dataset(json_paths, include_v=args.include_v)
    print(f'[INFO] Amostras de treino válidas: {len(metas)}')

    # Treina MLP
    mlp, scaler_X, scaler_y, metrics = train_mlp_params(X, y, hidden_layers=hidden_layers, max_iter=args.max_iter, seed=args.seed)

    # Relatório
    if args.print_report:
        print('\n===== RELATÓRIO DE TREINO =====')
        print(f"  Hidden: {hidden_layers}")
        print(f"  R² train/test: {metrics['r2_train']:.4f} / {metrics['r2_test']:.4f}")
        print(f"  n_train/n_test: {metrics['n_train']} / {metrics['n_test']}")

    # Salva modelo
    save_model(args.model_path, mlp, scaler_X, scaler_y)

    # Previsão em um JSON específico (opcional)
    if args.predict_json:
        Vv, Id, params_vec, meta = read_measured_data_from_json(args.predict_json)
        y_pred = predict_params(mlp, scaler_X, scaler_y, Vv, Id, include_v=args.include_v)
        print('\n===== PREVISÃO =====')
        print(f"  JSON: {meta['json_path']}")
        print(f"  Parâmetros previstos (ordem {PARAM_ORDER}): {y_pred.tolist()}")
        if params_vec is not None:
            print(f"  Parâmetros informados (loaded_parameters): {params_vec.tolist()}")


if __name__ == '__main__':
    main()