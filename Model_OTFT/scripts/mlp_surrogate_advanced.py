"""
Scripto avançado para treinar e usar MLPs como:
- Mapeamento inverso: prever parâmetros do modelo a partir das curvas experimentais
- Mapeamento direto parametrizado: prever correntes a partir de [Vv_flat, params]

Este script NÃO altera arquivos existentes. Ele usa o modelo físico (TFTModel)
para gerar dados sintéticos e treina MLPs que auxiliam na otimização.

Como executar (exemplos):
  - python mlp_surrogate_advanced.py --json-path inputs/inputs_experiments.json --task both --print-report
  - python mlp_surrogate_advanced.py --json-path inputs/inputs_experiments.json --task inverse --n-samples 300
  - python mlp_surrogate_advanced.py --json-path inputs/inputs_experiments.json --task direct --hidden-direct 128 64 32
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
from scipy.optimize import minimize


# Imports do projeto com fallback
try:
    from modules_otft._read_data import ReadData
    from modules_otft._model import TFTModel
except Exception:
    ReadData = None
    TFTModel = None


def _safe_imports_or_fallback(json_path: str):
    """Garante acesso aos dados e ao modelo TFT com fallback mínimo."""
    # Carrega JSON de entrada
    with open(json_path, 'r', encoding='utf-8') as f:
        blocks = json.load(f)
    b0 = blocks[0]
    b1 = blocks[1] if len(blocks) > 1 else {}

    # Extrai informações principais
    directory = b0.get('path')
    type_read_data_exp = b0.get('type_read_data_exp', 'read original data')
    type_curve_plot = b0.get('type_curve_plot', 'linear')
    current_typic = b0.get('current_typic', 'A')
    scale_tr = b0.get('experimental_data_scale_transfer', 'A')
    scale_out = b0.get('experimental_data_scale_output', 'A')
    loaded_voltages = b0.get('loaded_voltages', '')

    # Parâmetros do modelo físico
    with_transistor = float(b1.get('with_transistor', '0.1'))
    type_of_transistor = b1.get('type_of_transistor', 'pFET')
    type_transistor_flag = 1 if str(type_of_transistor).lower().startswith('n') else -1
    resistance_scale = float(b1.get('resistance_scale', '1e4')) if b1.get('resistance_scale') is not None else None
    current_carry = float(b1.get('current_carry', '1e-6')) if b1.get('current_carry') is not None else None
    idleak_mode = b1.get('idleak_mode', 'unique idleak value')
    mult_idleak = 0 if 'unique' in idleak_mode else 1
    loaded_idleak = float(b1.get('loaded_idleak', '0')) if b1.get('loaded_idleak') is not None else 0.0

    # Vetor de parâmetros base (ordem: VTHO, DELTA, N, L, LAMBDA, VGCRIT, JTH, RS)
    loaded_params = b1.get('loaded_parameters', {})
    coeff_base = np.array([
        loaded_params.get('VTHO', 1.0),
        loaded_params.get('DELTA', 0.01),
        loaded_params.get('N', 100.0),
        loaded_params.get('L', 1.0),
        loaded_params.get('LAMBDA', 1000.0),
        loaded_params.get('VGCRIT', 30.0),
        loaded_params.get('JTH', 1.0),
        loaded_params.get('RS', 1.0),
    ], dtype=float)

    # Converte lista de tensões
    if isinstance(loaded_voltages, str):
        tension_list = [float(x.strip()) for x in loaded_voltages.split(',') if x.strip()]
    elif isinstance(loaded_voltages, list):
        tension_list = [float(x) for x in loaded_voltages]
    else:
        tension_list = []

    # Lê dados (preferência: ReadData)
    if ReadData is not None:
        rd = ReadData()
        path_voltages = rd.read_files_experimental(directory=directory, list_tension=tension_list)
        Vv, Id, input_voltage, n_points, count_transfer, count_output = rd.load_data(
            type_read_data_exp, path_voltages, current_typic, scale_tr, scale_out, type_curve_plot
        )
    else:
        # Fallback mínimo: ler CSVs para estimar Vv/Id em formato simplificado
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
        # Supõe colunas: primeira coluna tensão, segunda corrente
        # Uniformiza número de pontos usando mínimo (read original data)
        min_len = min(len(df) for df in dfs)
        V_cols = []
        I_cols = []
        for df in dfs:
            V_cols.append(df.iloc[:min_len, 0].to_numpy())
            I_cols.append(df.iloc[:min_len, 1].to_numpy())
        Vv = np.column_stack(V_cols)
        Id = np.column_stack(I_cols)
        input_voltage = tension_list
        n_points = min_len
        count_transfer = len(transfer_files)
        count_output = len(output_files)

    # Instancia modelo físico TFT
    if TFTModel is not None:
        tft = TFTModel(
            tension_list=input_voltage,
            n_points=n_points,
            type_curve=type_curve_plot,
            current_typic=current_typic,
            scale_factor=scale_tr,  # usa escala de transfer por padrão
            idleak=loaded_idleak,
            mult_idleak=mult_idleak,
            type_data=0,  # 0: transfer (para vetores), mas o método lida com ambos
            type_transitor=type_transistor_flag,
            curv_transfer=count_transfer,
            with_transistor=with_transistor,
            sr_resistance=resistance_scale,
            curr_carry=current_carry,
        )
    else:
        tft = None

    return {
        'Vv': Vv,
        'Id': Id,
        'input_voltage': input_voltage,
        'n_points': n_points,
        'count_transfer': count_transfer,
        'count_output': count_output,
        'tft': tft,
        'coeff_base': coeff_base,
        'type_curve_plot': type_curve_plot,
    }


def generate_param_variations(base: np.ndarray, n_samples: int, rel_var: float, seed: int = 42) -> np.ndarray:
    """Gera variações de parâmetros ± rel_var em torno do vetor base."""
    rng = np.random.default_rng(seed)
    low = (1.0 - rel_var) * base
    high = (1.0 + rel_var) * base
    samples = rng.uniform(low, high, size=(n_samples, base.size))
    return samples


def simulate_currents_for_params(tft: TFTModel, Vv: np.ndarray, params_samples: np.ndarray) -> np.ndarray:
    """Simula correntes (flatten) para cada conjunto de parâmetros usando o modelo físico."""
    Y = []
    for p in params_samples:
        y = tft.calc_model(Vv, *p)
        Y.append(np.ravel(y))
    return np.vstack(Y)


def build_inverse_dataset(Id_sim: np.ndarray, Vv_flat: np.ndarray, params_samples: np.ndarray, include_v: bool = True):
    """Constroi X,y para mapeamento inverso: X=Id_flat [+ Vv_flat], y=params."""
    X_parts = [Id_sim]
    if include_v:
        X_parts.append(np.tile(Vv_flat, (Id_sim.shape[0], 1)))
    X = np.hstack(X_parts)
    y = params_samples.astype(float)
    return X, y


def build_direct_dataset(Vv_flat: np.ndarray, params_samples: np.ndarray, Id_sim: np.ndarray):
    """Constroi X,y para mapeamento direto: X=[Vv_flat || params], y=Id_flat."""
    n = params_samples.shape[0]
    Vv_rep = np.tile(Vv_flat, (n, 1))
    X = np.hstack([Vv_rep, params_samples])
    y = Id_sim.astype(float)
    return X, y


def train_mlp(X: np.ndarray, y: np.ndarray, hidden_layers: Tuple[int, ...], max_iter: int = 300, tol: float = 1e-4,
              verbose: bool = True, seed: int = 42) -> Tuple[MLPRegressor, StandardScaler, Optional[StandardScaler], dict]:
    """Treina MLP com scalers. Retorna modelo, scaler_X, scaler_y (se multi-saída), e métricas de validação."""
    scaler_X = StandardScaler()
    Xs = scaler_X.fit_transform(X)

    scaler_y = None
    # Normaliza y se for multi-saída com dimensão grande (currents). Para parâmetros (8), opcional.
    if y.ndim == 2 and y.shape[1] > 20:
        scaler_y = StandardScaler()
        ys = scaler_y.fit_transform(y)
    else:
        ys = y

    X_train, X_test, y_train, y_test = train_test_split(Xs, ys, test_size=0.2, random_state=seed)

    mlp = MLPRegressor(
        hidden_layer_sizes=hidden_layers,
        activation='relu',
        solver='adam',
        learning_rate='adaptive',
        learning_rate_init=0.001,
        max_iter=max_iter,
        tol=tol,
        verbose=verbose,
        random_state=seed,
    )
    mlp.fit(X_train, y_train)

    # Métricas simples
    train_score = mlp.score(X_train, y_train)
    test_score = mlp.score(X_test, y_test)
    metrics = {
        'train_score': float(train_score),
        'test_score': float(test_score),
    }
    return mlp, scaler_X, scaler_y, metrics


def predict_params_from_curves(mlp_inv: MLPRegressor, scaler_X: StandardScaler, Id_flat: np.ndarray, Vv_flat: np.ndarray,
                               include_v: bool = True, scaler_y: Optional[StandardScaler] = None) -> np.ndarray:
    X_parts = [Id_flat]
    if include_v:
        X_parts.append(Vv_flat)
    X = np.concatenate(X_parts, axis=0).reshape(1, -1)
    Xs = scaler_X.transform(X)
    y_pred = mlp_inv.predict(Xs)
    if scaler_y is not None:
        # Caso parâmetros tenham sido normalizados (normalmente não)
        y_pred = scaler_y.inverse_transform(y_pred)
    return y_pred.ravel()


def objective_physical(params: np.ndarray, tft: TFTModel, Vv: np.ndarray, Id_target_flat: np.ndarray) -> float:
    y_model = tft.calc_model(Vv, *params)
    y_model = np.ravel(y_model)
    return float(np.mean((y_model - Id_target_flat) ** 2))


def objective_mlp_direct(params: np.ndarray, mlp_dir: MLPRegressor, scaler_X: StandardScaler,
                         scaler_y: Optional[StandardScaler], Vv_flat: np.ndarray, Id_target_flat: np.ndarray) -> float:
    X = np.concatenate([Vv_flat, params], axis=0).reshape(1, -1)
    Xs = scaler_X.transform(X)
    y_pred = mlp_dir.predict(Xs)
    if scaler_y is not None:
        y_pred = scaler_y.inverse_transform(y_pred)
    y_pred = y_pred.ravel()
    return float(np.mean((y_pred - Id_target_flat) ** 2))


def run_pipeline(json_path: str, task: str, n_samples: int, rel_var: float, include_v: bool,
                 hidden_inv: Tuple[int, ...], hidden_dir: Tuple[int, ...], max_iter: int,
                 print_report: bool, seed: int):
    # Preparação de dados e modelo físico
    data = _safe_imports_or_fallback(json_path)
    Vv = data['Vv']
    Id = data['Id']
    tft = data['tft']
    coeff_base = data['coeff_base']

    if tft is None:
        print('[ERRO] Não foi possível instanciar TFTModel. Verifique dependências do projeto.')
        return

    Vv_flat = np.ravel(Vv)
    Id_flat = np.ravel(Id)

    # Gera amostras de parâmetros e simula correntes
    params_samples = generate_param_variations(coeff_base, n_samples=n_samples, rel_var=rel_var, seed=seed)
    Id_sim = simulate_currents_for_params(tft, Vv, params_samples)

    results = {}

    if task in ('inverse', 'both'):
        # Dataset inverso: X=Id_sim (+ Vv), y=params
        X_inv, y_inv = build_inverse_dataset(Id_sim, Vv_flat, params_samples, include_v=include_v)
        mlp_inv, scaler_X_inv, scaler_y_inv, metrics_inv = train_mlp(
            X_inv, y_inv, hidden_layers=hidden_inv, max_iter=max_iter, tol=1e-4, verbose=True, seed=seed
        )

        # Prever parâmetros iniciais a partir dos dados experimentais
        params_pred = predict_params_from_curves(mlp_inv, scaler_X_inv, Id_flat, Vv_flat, include_v=include_v, scaler_y=scaler_y_inv)

        # Refinar com modelo físico (Nelder-Mead)
        res_phys = minimize(
            lambda p: objective_physical(p, tft, Vv, Id_flat),
            params_pred,
            method='Nelder-Mead',
            options={'maxiter': 200, 'disp': True}
        )
        results['inverse'] = {
            'mlp_metrics': metrics_inv,
            'params_pred_initial': params_pred.tolist(),
            'params_refined_physical': res_phys.x.tolist(),
            'mse_physical': float(res_phys.fun),
        }

    if task in ('direct', 'both'):
        # Dataset direto: X=[Vv || params], y=Id_sim
        X_dir, y_dir = build_direct_dataset(Vv_flat, params_samples, Id_sim)
        mlp_dir, scaler_X_dir, scaler_y_dir, metrics_dir = train_mlp(
            X_dir, y_dir, hidden_layers=hidden_dir, max_iter=max_iter, tol=1e-4, verbose=True, seed=seed
        )

        # Se rodamos também o inverso, podemos usar os params iniciais; caso contrário, usa base
        params_init = results.get('inverse', {}).get('params_pred_initial', coeff_base.tolist())
        params_init = np.array(params_init, dtype=float)

        # Otimização rápida no espaço MLP
        res_mlp = minimize(
            lambda p: objective_mlp_direct(p, mlp_dir, scaler_X_dir, scaler_y_dir, Vv_flat, Id_flat),
            params_init,
            method='Nelder-Mead',
            options={'maxiter': 200, 'disp': True}
        )

        # Refinamento final com modelo físico
        res_phys2 = minimize(
            lambda p: objective_physical(p, tft, Vv, Id_flat),
            res_mlp.x,
            method='Nelder-Mead',
            options={'maxiter': 200, 'disp': True}
        )

        results['direct'] = {
            'mlp_metrics': metrics_dir,
            'params_init': params_init.tolist(),
            'params_refined_mlp': res_mlp.x.tolist(),
            'mse_mlp': float(res_mlp.fun),
            'params_refined_physical': res_phys2.x.tolist(),
            'mse_physical': float(res_phys2.fun),
        }

    # Relatório
    if print_report:
        print('\n===== RELATÓRIO =====')
        if 'inverse' in results:
            inv = results['inverse']
            print('\n[INVERSE]')
            print(f"  MLP R2 (train/test): {inv['mlp_metrics']['train_score']:.4f} / {inv['mlp_metrics']['test_score']:.4f}")
            print(f"  Params iniciais (MLP): {inv['params_pred_initial']}")
            print(f"  Refinado (modelo físico) MSE: {inv['mse_physical']:.6e}")
            print(f"  Params refinados (físico): {inv['params_refined_physical']}")
        if 'direct' in results:
            dir_ = results['direct']
            print('\n[DIRECT PARAM]')
            print(f"  MLP R2 (train/test): {dir_['mlp_metrics']['train_score']:.4f} / {dir_['mlp_metrics']['test_score']:.4f}")
            print(f"  Params init: {dir_['params_init']}")
            print(f"  Refinado (MLP) MSE: {dir_['mse_mlp']:.6e}")
            print(f"  Params refinados (MLP): {dir_['params_refined_mlp']}")
            print(f"  Refinado (físico) MSE: {dir_['mse_physical']:.6e}")
            print(f"  Params refinados (físico): {dir_['params_refined_physical']}")

    return results


def parse_hidden(values: List[str]) -> Tuple[int, ...]:
    out = []
    for v in values:
        if isinstance(v, int):
            out.append(v)
        elif isinstance(v, str):
            v = v.strip()
            if not v:
                continue
            if ',' in v:
                out.extend(int(x.strip()) for x in v.split(',') if x.strip())
            else:
                out.append(int(v))
        else:
            raise ValueError(f'Valor inválido para hidden layer: {v}')
    return tuple(out)


def main():
    parser = argparse.ArgumentParser(description='Treina e usa MLPs para otimização (inverso e direto).')
    parser.add_argument('--json-path', type=str, default=os.path.join('inputs', 'inputs_experiments.json'))
    parser.add_argument('--task', type=str, default='both', choices=['inverse', 'direct', 'both'])
    parser.add_argument('--n-samples', type=int, default=200, help='Número de amostras sintéticas de parâmetros')
    parser.add_argument('--rel-var', type=float, default=0.3, help='Variação relativa ± em torno dos parâmetros base')
    parser.add_argument('--include-v', action='store_true', help='Incluir Vv_flat em X do mapeamento inverso')
    parser.add_argument('--hidden-inv', nargs='*', default=['128', '64'], help='Camadas ocultas para inverso')
    parser.add_argument('--hidden-direct', nargs='*', default=['128', '64', '32'], help='Camadas ocultas para direto')
    parser.add_argument('--max-iter', type=int, default=300, help='Máximo de iterações do MLP')
    parser.add_argument('--seed', type=int, default=42)
    parser.add_argument('--print-report', action='store_true')

    args = parser.parse_args()
    hidden_inv = parse_hidden(args.hidden_inv)
    hidden_dir = parse_hidden(args.hidden_direct)

    run_pipeline(
        json_path=args.json_path,
        task=args.task,
        n_samples=args.n_samples,
        rel_var=args.rel_var,
        include_v=args.include_v,
        hidden_inv=hidden_inv,
        hidden_dir=hidden_dir,
        max_iter=args.max_iter,
        print_report=args.print_report,
        seed=args.seed,
    )


if __name__ == '__main__':
    main()