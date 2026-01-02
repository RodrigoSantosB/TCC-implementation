"""
Gerador de dados sintéticos (sem ruído) para OTFT usando a classe TFTModel fornecida

Instruções:
- Coloque este arquivo no mesmo diretório do arquivo que contém a classe TFTModel,
  ou ajuste o import (de "tft_model" abaixo) para apontar para o módulo correto.
- Executar: python gerador_sintetico_otft.py --mode transfer --n_points 200

O script gera dois modos principais:
- transfer : varre Vg (curvas transferência) para vários Vds constantes
- output   : varre Vd (curvas saída) para vários Vgs constantes

Saída:
- arquivos .npz e .csv gerados na pasta ./output_data

"""

import os
import argparse
import numpy as np
import pandas as pd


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


def generate_transfer_curves(Vg_min, Vg_max, n_points, Vds_list, model_kwargs):
    """Gera curvas de transferência: Vg varia, Vds é constante (lista de Vds)."""
    Vg = np.linspace(Vg_min, Vg_max, n_points)
    curves = np.zeros((n_points, len(Vds_list)))

    for j, Vds in enumerate(Vds_list):
        # Para cada Vds, instanciamos o modelo com tension_list = [Vds]
        tlist = [float(Vds)]
        m = TFTModel(tension_list=tlist,
                     n_points=n_points,
                     type_curve='linear',
                     current_typic='A',
                     scale_factor='A',
                     idleak=0,
                     mult_idleak=0,
                     type_data=0,           # transfer
                     type_transitor=-1,
                     curv_transfer=1,
                     with_transistor=model_kwargs.get('with_transistor', 0.1),
                     sr_resistance=model_kwargs.get('sr_resistance', None),
                     curr_carry=model_kwargs.get('curr_carry', None))

        Id = m.calc_model(Vg,
                          Vtho=model_kwargs.get('Vtho', 1.0),
                          Delta=model_kwargs.get('Delta', 1.0),
                          N=model_kwargs.get('N', 1.0),
                          L=model_kwargs.get('L', 1.0),
                          Lambda=model_kwargs.get('Lambda', 1.0),
                          Vcrit=model_kwargs.get('Vcrit', 1.0),
                          Jth=model_kwargs.get('Jth', 1.0),
                          Rs=model_kwargs.get('Rs', 1.0))

        # calc_model normalmente retorna um vetor ravel; garantimos shape (n_points,)
        Id = np.array(Id).ravel()
        curves[:, j] = Id

    return Vg, np.array(Vds_list), curves


def generate_output_curves(Vd_min, Vd_max, n_points, Vgs_list, model_kwargs):
    """Gera curvas de saída: Vd varia, Vg é constante (lista de Vgs)."""
    Vd = np.linspace(Vd_min, Vd_max, n_points)
    curves = np.zeros((n_points, len(Vgs_list)))

    for j, Vg_const in enumerate(Vgs_list):
        # Para cada Vg_const, passamos tension_list = [Vg_const] e V como Vd vetor
        tlist = [float(Vg_const)]
        m = TFTModel(tension_list=tlist,
                     n_points=n_points,
                     type_curve='log',
                     current_typic='A',
                     scale_factor='A',
                     idleak=0,
                     mult_idleak=0,
                     type_data=1,           # output curves
                     type_transitor=-1,
                     curv_transfer=0,
                     with_transistor=model_kwargs.get('with_transistor', 0.1),
                     sr_resistance=model_kwargs.get('sr_resistance', None),
                     curr_carry=model_kwargs.get('curr_carry', None))

        Id = m.calc_model(Vd,
                          Vtho=model_kwargs.get('Vtho', 1.0),
                          Delta=model_kwargs.get('Delta', 1.0),
                          N=model_kwargs.get('N', 1.0),
                          L=model_kwargs.get('L', 1.0),
                          Lambda=model_kwargs.get('Lambda', 1.0),
                          Vcrit=model_kwargs.get('Vcrit', 1.0),
                          Jth=model_kwargs.get('Jth', 1.0),
                          Rs=model_kwargs.get('Rs', 1.0))

        Id = np.array(Id).ravel()
        curves[:, j] = Id

    return Vd, np.array(Vgs_list), curves


def save_transfer_csv(output_dir, Vg, Vds_list, curves, prefix='transfer'):
    os.makedirs(output_dir, exist_ok=True)
    # DataFrame: coluna Vg e colunas Id_Vds_{value}
    df = pd.DataFrame({'Vg': Vg})
    for j, Vds in enumerate(Vds_list):
        df[f'Id_Vds_{Vds:.3f}'] = curves[:, j]

    csv_path = os.path.join(output_dir, f'{prefix}.csv')
    npz_path = os.path.join(output_dir, f'{prefix}.npz')
    df.to_csv(csv_path, index=False)
    np.savez(npz_path, Vg=Vg, Vds_list=Vds_list, curves=curves)
    return csv_path, npz_path


def save_output_csv(output_dir, Vd, Vgs_list, curves, prefix='output'):
    os.makedirs(output_dir, exist_ok=True)
    df = pd.DataFrame({'Vd': Vd})
    for j, Vg in enumerate(Vgs_list):
        df[f'Id_Vg_{Vg:.3f}'] = curves[:, j]

    csv_path = os.path.join(output_dir, f'{prefix}.csv')
    npz_path = os.path.join(output_dir, f'{prefix}.npz')
    df.to_csv(csv_path, index=False)
    np.savez(npz_path, Vd=Vd, Vgs_list=Vgs_list, curves=curves)
    return csv_path, npz_path


def parse_args():
    p = argparse.ArgumentParser(description='Gerador sintético OTFT (sem ruído)')
    p.add_argument('--mode', choices=['transfer', 'output'], default='transfer')
    p.add_argument('--n_points', type=int, default=200)
    p.add_argument('--Vg_min', type=float, default=-20.0)
    p.add_argument('--Vg_max', type=float, default=20.0)
    p.add_argument('--Vd_min', type=float, default=0.0)
    p.add_argument('--Vd_max', type=float, default=20.0)
    p.add_argument('--Vds_values', type=float, nargs='+', default=[0.1, 1.0, 5.0])
    p.add_argument('--Vgs_values', type=float, nargs='+', default=[0.0, 1.0, 5.0])
    p.add_argument('--output_dir', type=str, default='output_data')
    # Model physical parameters (defaults podem ser ajustados)
    p.add_argument('--Vtho', type=float, default=1.0)
    p.add_argument('--Delta', type=float, default=1.0)
    p.add_argument('--N', type=float, default=1.0)
    p.add_argument('--L', type=float, default=1.0)
    p.add_argument('--Lambda', type=float, default=1.0)
    p.add_argument('--Vcrit', type=float, default=1.0)
    p.add_argument('--Jth', type=float, default=1.0)
    p.add_argument('--Rs', type=float, default=1.0)
    p.add_argument('--with_transistor', type=float, default=0.1)
    return p.parse_args()


def main():
    args = parse_args()

    model_kwargs = dict(Vtho=args.Vtho,
                        Delta=args.Delta,
                        N=args.N,
                        L=args.L,
                        Lambda=args.Lambda,
                        Vcrit=args.Vcrit,
                        Jth=args.Jth,
                        Rs=args.Rs,
                        sr_resistance=None,
                        curr_carry=None,
                        with_transistor=args.with_transistor)

    if args.mode == 'transfer':
        Vg, Vds_list, curves = generate_transfer_curves(args.Vg_min, args.Vg_max, args.n_points, args.Vds_values, model_kwargs)
        csv_path, npz_path = save_transfer_csv(args.output_dir, Vg, Vds_list, curves)
        print(f'Transfer dataset salvo: {csv_path}  e {npz_path}')

    else:
        Vd, Vgs_list, curves = generate_output_curves(args.Vd_min, args.Vd_max, args.n_points, args.Vgs_values, model_kwargs)
        csv_path, npz_path = save_output_csv(args.output_dir, Vd, Vgs_list, curves)
        print(f'Output dataset salvo: {csv_path}  e {npz_path}')


if __name__ == '__main__':
    main()
