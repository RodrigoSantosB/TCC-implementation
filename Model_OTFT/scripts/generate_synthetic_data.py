#!/usr/bin/env python3
"""
Gera dados sintéticos com controle granular sobre a variação de voltagens (Vd, Vg) e parâmetros do modelo.
"""
from __future__ import annotations
import argparse
import json
import os
import re
import math
from pathlib import Path
from typing import List, Dict, Any

import numpy as np
import pandas as pd
from tqdm import tqdm

import sys
# Obtém o diretório atual do script
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
sys.path.append(parent_dir)

# Import do modelo TFTModel (Presume-se que 'modules_otft' está no path pai)
try:
    import modules_otft 
    from modules_otft._model import TFTModel
except ImportError:
    print("ERRO: Certifique-se de que 'modules_otft' e o módulo '_model' estão no diretório pai.")
    sys.exit(1)


# --- FUNÇÕES AUXILIARES DE PARSING E MAPAÇÃO ---

def parse_loaded_voltages(value) -> List[float]:
    """Converte uma string como "-2, -50, -30" ou uma lista em lista de floats."""
    if value is None: return []
    if isinstance(value, list): return [float(v) for v in value]
    if isinstance(value, str):
        nums = re.findall(r"-?\d+\.?\d*", value)
        return [float(n) for n in nums]
    raise ValueError("Formato de loaded_voltages não reconhecido")


def parse_idleak(value):
    """Parseia `loaded_idleak` que pode ser um número, uma string com vírgulas ou uma lista."""
    if value is None: return 0.0, 0
    if isinstance(value, (int, float)): return float(value), 0
    if isinstance(value, list): return [float(v) for v in value], 1
    if isinstance(value, str):
        nums = re.findall(r"-?\d+\.?\d*(?:e[-+]?\d+)?", value)
        if len(nums) == 1: return float(nums[0]), 0
        elif len(nums) > 1: return [float(n) for n in nums], 1
        else: return float(value), 0
    raise ValueError("Formato de loaded_idleak não reconhecido")


def map_parameters(pdict: dict):
    # Mapear nomes do JSON para a ordem esperada por calc_model
    return (
        float(pdict.get("VTHO", 1.0)),
        float(pdict.get("DELTA", 1.0)),
        float(pdict.get("N", 1.0)),
        float(pdict.get("L", 1.0)),
        float(pdict.get("LAMBDA", 1.0)),
        float(pdict.get("VGCRIT", 1.0)),
        float(pdict.get("JTH", 1.0)),
        float(pdict.get("RS", 1.0)),
    )


def get_parameter_keys() -> List[str]:
    return ["VTHO", "DELTA", "N", "L", "LAMBDA", "VGCRIT", "JTH", "RS"]


def parse_param_shifts(shifts: str) -> Dict[str, float]:
    """
    Parseia a string de shifts de parâmetros (ex: "VTHO=10,RS=5") para um dicionário.
    """
    if not shifts:
        return {}
    shift_dict = {}
    try:
        for item in shifts.split(','):
            key, value = item.strip().split('=')
            if key in get_parameter_keys():
                shift_dict[key.upper()] = float(value)
    except Exception as e:
        print(f"Aviso: Formato de --param-shift inválido. Usando shift 0 para todos. Erro: {e}")
        return {}
    return shift_dict


def perturb_parameters(base_params: dict, shifts: Dict[str, float], n: int, seed: int = None) -> List[dict]:
    """
    Gera n conjuntos de parâmetros variados, aplicando o shift % definido em 'shifts'.
    Parâmetros não listados em 'shifts' permanecem FIXOS.
    """
    rng = np.random.default_rng(seed)
    variants = []
    
    # 1. REMOVIDO: Não adicionamos mais a versão base como primeira variante.
    
    # 2. O loop agora roda N vezes para gerar N variações sintéticas.
    for _ in range(n): 
        new_params = {}
        for key, base_val_str in base_params.items():
            key = key.upper()
            base_val = float(base_val_str)
            
            if key in shifts:
                factor = shifts[key] / 100.0
                
                low = 1.0 - factor
                high = 1.0 + factor
                low = max(1e-9, low) # Garante fator positivo
                
                perturb_factor = rng.uniform(low, high)
                new_val = base_val * perturb_factor
                
                # Garante que N, L, Lambda, JTH, RS sejam positivos (física)
                if key in ['N', 'L', 'LAMBDA', 'JTH', 'RS']:
                     new_val = max(1e-12, new_val)
                
                new_params[key] = new_val
            else:
                # Parâmetro não listado no shift: permanece FIXO
                new_params[key] = base_val
            
        variants.append(new_params)
    
    return variants


def apply_voltage_shifts(tensions_base: List[float], shift: float, n: int, mode: str, seed: int = None) -> List[List[float]]:
    """
    Gera n listas de tensões variadas. Se shift=5V e mode='systematic', gera -5V, 0V, 5V, etc.
    """
    if shift == 0:
        return [tensions_base]
        
    rng = np.random.default_rng(seed)
    # Lista de offsets a serem aplicados em *cada* tensão base
    # O linspace já gera N pontos, cobrindo o range [-shift, shift]
    offsets = np.linspace(-shift, shift, max(1, n)) 
    
    shifted_variants = []
    if mode == "systematic":
        for off in offsets:
            shifted_variants.append([v + off for v in tensions_base])
    elif mode == "random":
        for _ in range(n):
            # Cria um ruído diferente para cada tensão base
            noise = rng.uniform(low=-shift, high=shift, size=len(tensions_base))
            shifted_variants.append([v + n for v, n in zip(tensions_base, noise)])

    return shifted_variants


def build_V_matrix(voltages: List[float], n_points: int, count_transfer: int, type_transistor: str = 'pFET') -> np.ndarray:
    """
    Cria uma matriz V (n_points x n_tensions) para varredura Densa do eixo.
    IMPORTANTE: Os valores de sweep (eixo X) são sempre FIXOS, de -80.0V a 10.0V.
    """
    n_tensions = len(voltages)
    V = np.zeros((n_points, n_tensions))

    # Estes são os valores de SWEEP FIXOS (EIXO X)
    V_min = -80.0
    V_max = 10.0 
    
    dense_sweep_vg = np.linspace(V_min, V_max, n_points)
    dense_sweep_vd = np.linspace(V_min, 0.0, n_points)

    for i in range(n_tensions):
        if i < count_transfer:
            # Transferência: Vg SWEEP, Vd FIXO (no voltages[i])
            V[:, i] = dense_sweep_vg
        else:
            # Saída: Vd SWEEP, Vg FIXO (no voltages[i])
            V[:, i] = dense_sweep_vd
            
    return V


def save_curves(V_matrix: np.ndarray, Id_matrix: np.ndarray, tensions: List[float], count_transfer: int, out_dir: Path, params_dict: Dict[str, float], original_tensions: List[float]):
    """
    Salva cada curva (coluna) em um arquivo CSV individual e salva os parâmetros usados em um JSON.
    Usa 'tensions' (a lista de tensões da variante) para nomear os arquivos.
    """
    n_points, n_tensions = V_matrix.shape
    os.makedirs(out_dir, exist_ok=True)
    
    # 1. Salvar os parâmetros que geraram estas curvas (TARGET da MLP)
    with open(out_dir / 'parameters_used.json', 'w', encoding='utf-8') as f:
        json.dump(params_dict, f, indent=4)
        
    # 2. Salvar as curvas (INPUT da MLP)
    for i, tension in enumerate(tensions):
        sweep = V_matrix[:, i]
        ids = Id_matrix[:, i]
        
        name_type = "transfer" if i < count_transfer else "output"
        
        # Nome da tensão fixa da curva: usa a tensão atual (tension), que é a variante perturbada
        v_abs_current = int(abs(round(tension)))
        
        # O nome do arquivo reflete a nova tensão FIXA se a variação foi ativada
        filename = out_dir / f"{name_type}-{v_abs_current}V.csv"
        
        # Colunas 0 (Voltagem de Sweep) e 1 (Corrente Calculada)
        df = pd.DataFrame({0: sweep, 1: ids})
        df.to_csv(filename, header=False, index=False)


def process_json_file(json_path: Path, output_root: Path, mode: str, n_variants: int, shift: float, n_points: int, seed: int, variation_mode: str, param_shifts: Dict[str, float]):
    
    with open(json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    items = data if isinstance(data, list) else [data]
    
    for item in items:
        # Extração de configurações
        tensions_base = parse_loaded_voltages(item.get('loaded_voltages'))
        count_transfer = int(item.get('curves_transfer', 0))
        type_curve_plot = item.get('type_curve_plot', 'linear') 
        current_typic = item.get('current_typic', 'A')
        scale_transfer = item.get('experimental_data_scale_transfer', 'A')
        
        loaded_params = item.get('loaded_parameters', {})
        idleak_raw = item.get('loaded_idleak', 0)
        idleak, mult_idleak = parse_idleak(idleak_raw)
        type_transistor = item.get('type_of_transistor', 'pFET')

        # --- 1. DEFINIÇÃO DE VARIAÇÕES ---
        
        # A) Variações de Parâmetros (Y)
        if variation_mode in ['param_only', 'both']:
            # Retorna N VARIAÇÕES SINTÉTICAS dos parâmetros
            param_variants = perturb_parameters(loaded_params, param_shifts, n_variants, seed=seed)
        else:
            # Apenas os parâmetros base (fixos)
            param_variants = [loaded_params]

        # B) Variações de Voltagem (Tensão Fixa Vd/Vg)
        if variation_mode in ['voltage_only', 'both']:
            # Retorna N VARIAÇÕES SINTÉTICAS das tensões fixas (perturbadas)
            tension_variants = apply_voltage_shifts(tensions_base, shift, n_variants, mode, seed=seed)
        else:
            # Caso 'param_only': A lista de tensões base permanece FIXA
            tension_variants = [tensions_base]
        
        # Agrupa as variantes para o loop
        if variation_mode == 'both':
            variants_to_process = list(zip(param_variants, tension_variants))
        elif variation_mode == 'voltage_only':
            variants_to_process = [(loaded_params, t) for t in tension_variants]
        else: # param_only
            # Parâmetros variam, tensões base (FIXAS)
            variants_to_process = [(p, tensions_base) for p in param_variants]
            
        num_variants_final = len(variants_to_process)
        
        # --- 2. LOOP DE SIMULAÇÃO HÍBRIDA ---
        json_name = json_path.stem
        print(f"  -> Processando {num_variants_final} variantes ({variation_mode}) para {json_name}...")

        for vidx, (param_variant_dict, tensions_variant) in enumerate(tqdm(variants_to_process)):
            
            # build_V_matrix sempre cria o SWEEP (EIXO X) fixo
            Vmat = build_V_matrix(tensions_variant, n_points, count_transfer, type_transistor)
            param_tuple = map_parameters(param_variant_dict)
            
            # Instancia o Modelo com as TENSÕES FIXAS DA VARIANTE (que podem ou não ter sido perturbadas)
            model = TFTModel(tensions_variant, n_points, type_curve=type_curve_plot, current_typic=current_typic,
                             scale_factor=scale_transfer, idleak=idleak,
                             mult_idleak=mult_idleak, 
                             type_transitor=-1 if type_transistor == 'pFET' else 1, 
                             curv_transfer=count_transfer,
                             with_transistor=float(item.get('with_transistor', 0.1)))

            try:
                # Gerar matriz de correntes (RETORNO PURO DO MODELO)
                flat_id_calc = model.calc_model(Vmat, *param_tuple)
                Id_matrix = np.array(flat_id_calc).reshape((n_points, len(tensions_base)))
                
                # Pós-processamento: Tratamento de NaN e Inf
                idleak_value = float(idleak) if not isinstance(idleak, list) else np.median(idleak)
                Id_matrix = np.nan_to_num(Id_matrix, nan=idleak_value, posinf=1e30, neginf=-1e30)

                # --- RUÍDO TOTALMENTE ELIMINADO ---
                
                # --- AJUSTE DE POLARIDADE FINAL ---
                for i in range(Id_matrix.shape[1]):
                    if i < count_transfer:
                        # Curvas de Transferência: Forçar POSITIVO
                        Id_matrix[:, i] = np.abs(Id_matrix[:, i])
                    else:
                        # Curvas de Saída: Forçar NEGATIVO
                        Id_matrix[:, i] = -np.abs(Id_matrix[:, i])
                # --- FIM DO AJUSTE DE POLARIDADE ---
                
                # 4. SALVAR CURVAS INDIVIDUAIS
                # O nome do arquivo reflete a nova tensão fixa (tensions_variant)
                variant_dir = output_root / f"{json_name}_var{vidx+1}"
                save_curves(Vmat, Id_matrix, tensions_variant, count_transfer, variant_dir, param_variant_dict, tensions_base)

            except Exception as e:
                # print(f"  Aviso: Simulação falhou para a variante {vidx}: {e}")
                continue 


def main():
    parser = argparse.ArgumentParser(description="Gerador de dados sintéticos com controle granular de variação.")
    parser.add_argument('--inputs', '-i', default=str(Path(__file__).parents[1] / 'inputs'),
                        help='Diretório contendo os arquivos JSON de entrada')
    parser.add_argument('--out', '-o', default=str(Path(__file__).parents[1] / 'Dados sinteticos'),
                        help='Diretório raiz onde serão salvos os CSVs sintéticos')
    parser.add_argument('--mode', choices=['systematic', 'random'], default='random',
                        help='Modo de variação das tensões fixas (se usado no --variation).')
    parser.add_argument('--variation', choices=['voltage_only', 'param_only', 'both'], default='param_only',
                        help='Modo de variação: "voltage_only" (shift Vd/Vg), "param_only" (perturba parâmetros), ou "both".')
    parser.add_argument('--n', type=int, default=10, help='Número de variantes a gerar POR JSON.')
    parser.add_argument('--shift', type=float, default=5.0, help='Valor de shift/deslocamento (em Volts para tensão, ou %% para parâmetros não especificados).')
    parser.add_argument('--param-shift', type=str, default="",
                        help='Variação percentual para parâmetros específicos (ex: "VTHO=10,RS=5" para 10%% em VTHO e 5%% em RS). Ignora --shift para estes.')
    parser.add_argument('--npoints', type=int, default=100, help='Número de pontos em cada curva gerada (Densidade).')
    parser.add_argument('--seed', type=int, default=42, help='Semente aleatória.')

    args = parser.parse_args()

    param_shifts_dict = parse_param_shifts(args.param_shift)
    
    if (args.variation in ['param_only', 'both']) and not param_shifts_dict:
          print(f"Aviso: Usando --shift de {args.shift}%% para TODOS os parâmetros, pois --param-shift não foi especificado.")
          for key in get_parameter_keys():
              param_shifts_dict[key] = args.shift

    inputs_dir = Path(args.inputs)
    output_root = Path(args.out)

    json_files = list(inputs_dir.glob('*.json'))
    if len(json_files) == 0:
        print(f"Nenhum arquivo JSON encontrado em {inputs_dir}")
        return

    for jf in json_files:
        print(f"\n{'='*50}\nProcessando {jf.name} em modo: {args.variation} ...")
        process_json_file(jf, output_root, args.mode, args.n, args.shift, args.npoints, args.seed, args.variation, param_shifts_dict)

    print("\n\n" + '='*50)
    print("Geração Concluída.")
    print("="*50)


if __name__ == '__main__':
    main()