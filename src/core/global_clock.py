"""Relógio global do sistema simulado (requisito 1.1 do enunciado)."""

# O relógio global é uma variável global do programa, contada em ticks.
# Só existe uma cópia dela (como uma variável global em C): quem precisa saber o
# instante atual a consulta aqui, em vez de cada estado guardar o seu próprio relógio.
#
# Quem mexe nela:
#   avança  -> scale() (simulator.py), ao calcular o próximo tick
#   volta   -> Simulator.step_back, ao descartar o último estado do histórico
#   zera    -> Simulator.load, ao carregar uma configuração nova
global_clock = 0


# Devolve o instante atual da simulação.
def get_clock():
    return global_clock


# Coloca o relógio em um instante qualquer (usado ao voltar a simulação).
def set_clock(value):
    global global_clock
    global_clock = value


# Volta o relógio para o instante 0.
def reset_clock():
    set_clock(0)


# Avança o relógio em 1 tick.
def advance_clock():
    set_clock(global_clock + 1)
