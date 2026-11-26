"""Servidores de tarefas aperiódicas (projeto B, item 2): Background, Polling, Deferrable e Sporadic."""
# Um servidor é uma tarefa periódica especial, indicada pelo prefixo do ID (BSxx, PSxx, DSxx ou
# SSxx). Ele não tem trabalho próprio: quando ganha uma CPU, executa a aperiódica (ou esporádica)
# da frente da fila de aperiódicas, na ordem de chegada (FIFO, seção 2.8.2 do capítulo). A
# aperiódica sai da fila e passa a "Em atendimento": fica só com esse servidor até terminar,
# mesmo que ele perca a CPU ou a capacidade (item 2.2 do projeto B).
#
# Um servidor é UMA instância só (não cria cópias a cada período). Os campos dele no TCB:
#   duration        capacidade máxima C (ticks de execução por período)
#   period          período P de reposição da capacidade
#   deadline        prazo relativo: só serve para o EDF dar uma prioridade ao servidor
#   capacity        capacidade que ainda resta
#   serving         aperiódica que ele está atendendo (ou None)
#   period_start    início do período atual; next_replenish: início do próximo
#   replenishments  (só SS) reposições agendadas: lista de [instante, quantidade]
#   active_start    (só SS) início do intervalo ativo atual; consumed: consumo nesse intervalo
#
# Estados do servidor: Nova (antes do ingresso), Ociosa (sem capacidade ou sem pedido: não
# disputa CPU), Pronta (disputa CPU com as periódicas) e Executando.
#
# Regras de cada tipo (seção 2.8.1 do capítulo):
#   BS  usa só CPU que sobrou (prioridade mais baixa que qualquer tarefa); não tem capacidade.
#   PS  recebe C no início de cada período. Se não houver pedido na ativação, ou se os pedidos
#       acabarem, se suspende e perde a capacidade até o próximo período.
#   DS  recebe C no início de cada período e a conserva durante o período, mesmo sem pedidos.
#   SS  conserva a capacidade. O que for consumido num intervalo ativo volta P ticks depois do
#       início desse intervalo. Intervalo ativo aqui = período em que o servidor pode atender
#       (tem capacidade e pedido), uma simplificação da definição por níveis de prioridade.
#
# Sem nenhum servidor no sistema, as aperiódicas são atendidas por um Background Server
# assumido pelo simulador (orientação do professor): ver ensure_default_server.

from TCB import TCB, NEW, READY, RUNNING, QUEUED, BOUND, IDLE
from simulation_result import Event, TaskInfo, SystemEvent
from task_fields import BACKGROUND, POLLING, DEFERRABLE, SPORADIC_SERVER, PERIODIC


# Lista os servidores que ainda existem no estado (os removidos já saíram de all_tasks).
def servers_in(state):
    return [task for task in state.all_tasks if task.server_type is not None]


# Diz se o servidor tem algo para atender: a aperiódica que já pegou ou alguma na fila.
def has_demand(state, server):
    return server.serving is not None or len(state.tasks_in(QUEUED)) > 0


# Diz se ainda existe (ou vai existir) alguma aperiódica/esporádica para atender.
# Usado só para não encher o log com reposições depois que não há mais o que atender.
def aperiodic_work_left(state):
    for task in state.all_tasks:
        if task.server_type is None and task.kind != PERIODIC:
            return True
    return False


# Diz se o servidor pode disputar uma CPU agora.
def can_serve(state, server):
    if server.state == NEW:
        return False
    if server.server_type != BACKGROUND and server.capacity <= 0:
        return False
    return has_demand(state, server)


# Início do tick (depois das chegadas): repõe capacidades e atualiza quem disputa CPU.
def start_of_tick(state):
    ensure_default_server(state)
    for server in servers_in(state):
        if server.state == NEW:
            continue
        replenish(state, server)
        update_server_state(state, server)


# Se há aperiódica/esporádica para atender e nenhum servidor no sistema, cria um Background
# Server padrão (ID BS00, ou BS000... se já usado), que entra ocioso neste instante.
def ensure_default_server(state):
    if state.has_servers() or not aperiodic_work_left(state):
        return
    used_ids = [info.id for info in state.result.tasks]
    used_colors = [info.color for info in state.result.tasks]
    server_id = "BS00"
    while server_id in used_ids:
        server_id = server_id + "0"
    color = 0x808080
    while f"{color:06X}" in used_colors:
        color = color + 1
    # Capacidade, período e prazo não são usados pelo BS (ele não tem limite de capacidade).
    server = TCB([server_id, f"{color:06X}", str(state.tick), "1", "1", "1", "[]"])
    state.append_task(server)
    state.change_state(server, IDLE)
    state.result.tasks.append(TaskInfo(server))
    state.result.events.append(Event("arrival", state.tick, server.id, server.instance_number))
    state.result.system_events.append(SystemEvent(state.tick, f"Servidor {server_id} (background) assumido: "
                                                              "não há servidor para as aperiódicas"))
    state.log.append(f"No aperiodic server in the system: background server {server_id} assumed at tick {state.tick}.")


# Fim do tick (depois da execução): o PS sem pedidos se suspende; quem não pode mais
# atender sai da CPU.
def end_of_tick(state):
    for server in servers_in(state):
        if server.state == NEW:
            continue
        if (server.server_type == POLLING and server.capacity > 0 and server.state in (READY, RUNNING)
                and not has_demand(state, server)):
            server.capacity = 0
            state.log.append(f"Server {server.id}: no pending aperiodic request at tick {state.tick + 1}; "
                             f"suspended until tick {server.next_replenish}.")
        update_server_state(state, server)


# Repõe a capacidade conforme o tipo do servidor e avança o período de referência
# (usado pelo EDF como prazo do servidor).
def replenish(state, server):
    if server.server_type == BACKGROUND:
        return
    verbose = aperiodic_work_left(state)
    while server.next_replenish <= state.tick:
        server.period_start = server.next_replenish
        server.next_replenish = server.next_replenish + server.period
        server.absolute_deadline = server.period_start + server.deadline
        if server.server_type == POLLING or server.server_type == DEFERRABLE:
            before = server.capacity
            server.capacity = server.duration
            if server.server_type == POLLING and not has_demand(state, server):
                server.capacity = 0
                if verbose:
                    state.log.append(f"Server {server.id}: no aperiodic request at activation (tick {state.tick}); "
                                     f"capacity lost until tick {server.next_replenish}.")
            elif verbose and before != server.capacity:
                state.log.append(f"Server {server.id}: capacity replenished to {server.capacity} at tick {state.tick}.")

    if server.server_type == SPORADIC_SERVER:
        for item in list(server.replenishments):
            if item[0] <= state.tick:
                server.capacity = min(server.duration, server.capacity + item[1])
                server.replenishments.remove(item)
                state.log.append(f"Server {server.id}: {item[1]} unit(s) of capacity replenished at tick "
                                 f"{state.tick} (now {server.capacity}).")


# Põe o servidor para disputar CPU (Pronta) ou o tira da disputa (Ociosa).
def update_server_state(state, server):
    able = can_serve(state, server)
    if able and server.state == IDLE:
        state.change_state(server, READY)
        state.reschedule_needed = True
        if server.server_type == SPORADIC_SERVER and server.active_start is None:
            server.active_start = state.tick
            server.consumed = 0
    elif not able and (server.state == READY or server.state == RUNNING):
        if server.state == RUNNING:
            state.reschedule_needed = True
        state.change_state(server, IDLE)
        if server.server_type == SPORADIC_SERVER:
            end_active_interval(state, server)


# Servidor esporádico: fecha o intervalo ativo e agenda a reposição do que foi consumido nele.
def end_active_interval(state, server):
    if server.active_start is not None and server.consumed > 0:
        when = server.active_start + server.period
        server.replenishments.append([when, server.consumed])
        state.log.append(f"Server {server.id}: {server.consumed} unit(s) consumed since tick "
                         f"{server.active_start} will be replenished at tick {when}.")
    server.active_start = None
    server.consumed = 0


# O servidor tira da fila de aperiódicas a da frente (FIFO) e passa a atendê-la.
# Não faz nada se a fila estiver vazia.
def take_next_job(state, server):
    queue = state.tasks_in(QUEUED)
    if len(queue) == 0:
        return
    job = queue[0]
    state.change_state(job, BOUND)
    server.serving = job
    state.log.append(f"Server {server.id} takes {job.id}({job.instance_number}) from the aperiodic queue "
                     f"at tick {state.tick}.")


# O servidor, que está numa CPU, executa 1 tick da aperiódica que atende (pegando a da
# frente da fila se ainda não tiver uma). Devolve a aperiódica executada, ou None se não
# havia nenhuma para atender.
def serve_one_tick(state, server):
    if server.serving is None:
        take_next_job(state, server)
    if server.serving is None:
        return None
    job = server.serving
    job.computational_time += 1
    if server.server_type != BACKGROUND:
        server.capacity -= 1
    if server.server_type == SPORADIC_SERVER:
        server.consumed += 1
    return job
