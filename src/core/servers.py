"""Servidores de tarefas aperiódicas (projeto B, item 2): Background, Polling, Deferrable e Sporadic."""
# Um servidor é uma tarefa periódica especial, indicada pelo prefixo do ID (BSxx, PSxx, DSxx ou
# SSxx). Ele não tem trabalho próprio: é uma reserva de capacidade com uma prioridade. Ele tira
# aperiódicas (ou esporádicas) da frente da fila de aperiódicas (ordem da fila: ver abaixo,
# seção 2.8.2 do capítulo). A aperiódica sai da fila e passa a "Em atendimento": fica só com
# esse servidor até terminar, mesmo que perca a CPU ou que a capacidade acabe (item 2.2).
#
# Várias CPUs (orientação do professor): o servidor não fica preso a uma CPU. Cada aperiódica
# que ele atende ocupa a sua própria CPU, disputando-a com a prioridade do servidor (período
# no RM, prazo no EDF). Assim um servidor pode executar várias aperiódicas ao mesmo tempo:
#   BS        usa todas as CPUs que sobrarem, sem limite (não tem capacidade).
#   PS/DS/SS  a capacidade é global, por servidor: cada CPU que executa uma aperiódica dele
#             gasta 1 unidade por tick. Com capacidade k, no máximo k aperiódicas dele executam
#             no mesmo tick (1 tick = 1 unidade de tempo: a capacidade nunca fica negativa).
#
# Um servidor é UMA instância só (não cria cópias a cada período). Os campos dele no TCB:
#   duration        capacidade máxima C (ticks de execução por período)
#   period          período P de reposição da capacidade
#   deadline        prazo relativo: só serve para o EDF dar uma prioridade ao servidor
#   capacity        capacidade que ainda resta
#   serving         lista das aperiódicas que ele atende ("Em atendimento" ou "Executando")
#   period_start    início do período atual; next_replenish: início do próximo
#   replenishments  (só SS) reposições agendadas: lista de [instante, quantidade]
#   active_start    (só SS) início do intervalo ativo atual; consumed: consumo nesse intervalo
#                   (somando todas as CPUs)
#
# Estados do servidor: Nova (antes do ingresso), Ociosa (sem capacidade ou sem pedido: não
# disputa CPU), Pronta (disputa CPU) e Executando (alguma aperiódica dele está numa CPU).
# O servidor nunca fica ligado a uma CPU: quem fica na CPU é a aperiódica.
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
# Ordem da fila de aperiódicas (seção 2.8.2 e orientação do professor): a que tem prazo é
# atendida por EDF (menor prazo absoluto primeiro); a sem prazo (prazo 0) fica depois, por
# ordem de chegada (FIFO). Prazos iguais também seguem a ordem de chegada.
#
# Sem nenhum servidor no sistema, as aperiódicas não vão para a fila: concorrem diretamente
# com as periódicas pela CPU (orientação do professor). Ver simulator.release_arrivals.

from TCB import NEW, READY, RUNNING, QUEUED, BOUND, IDLE
from simulation_result import Event
from task_fields import BACKGROUND, POLLING, DEFERRABLE, SPORADIC_SERVER, PERIODIC


# Lista os servidores que ainda existem no estado (os removidos já saíram de all_tasks).
def servers_in(state):
    return [task for task in state.all_tasks if task.server_type is not None]


# Diz se o servidor tem algo para atender: alguma aperiódica que já pegou ou alguma na fila.
def has_demand(state, server):
    return len(server.serving) > 0 or len(state.tasks_in(QUEUED)) > 0


# Aperiódicas do servidor que estão numa CPU neste momento.
def running_jobs(server):
    return [job for job in server.serving if job.state == RUNNING]


# Diz se o servidor está disputando CPU (Pronta ou Executando).
def is_competing(server):
    return server.state == READY or server.state == RUNNING


# Ordem de preferência entre as aperiódicas de um mesmo servidor: a mesma da fila (EDF para
# quem tem prazo, depois ordem de chegada).
def job_order(job):
    return (job.absolute_deadline, job.arrival, job.instance_number, job.id)


# Aperiódicas que o servidor já atende, na ordem em que devem receber CPU: primeiro as que
# já estão executando (para não trocar à toa), depois as demais na ordem da fila.
def ordered_jobs(server):
    return sorted(server.serving, key=lambda job: (job.state != RUNNING,) + job_order(job))


# Quantas aperiódicas do servidor podem executar ao mesmo tempo neste tick.
def parallel_limit(server, num_cpus):
    if server.server_type == BACKGROUND:
        return num_cpus
    return server.capacity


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
    for server in servers_in(state):
        if server.state == NEW:
            continue
        replenish(state, server)
        update_server_state(state, server)


# Fim do tick (depois da execução): o PS sem pedidos se suspende; quem não pode mais
# atender sai da CPU.
def end_of_tick(state):
    for server in servers_in(state):
        if server.state == NEW:
            continue
        if (server.server_type == POLLING and server.capacity > 0 and server.state in (READY, RUNNING)
                and not has_demand(state, server)):
            server.capacity = 0
            state.result.events.append(Event("budget_discarded", state.tick + 1, server.id, server.instance_number))
            state.log.append(f"Server {server.id}: no pending aperiodic request at tick {state.tick + 1}; "
                             f"suspended until tick {server.next_replenish}.")
        update_server_state(state, server)


# Repõe a capacidade conforme o tipo do servidor e avança o período de referência
# (usado pelo EDF como prazo do servidor).
def replenish(state, server):
    if server.server_type == BACKGROUND:
        return
    capacity_before = server.capacity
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
                state.result.events.append(Event("budget_discarded", state.tick, server.id, server.instance_number))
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

    # Reposições simultâneas aparecem como um único marcador no Gantt.
    if server.capacity > capacity_before:
        state.result.events.append(Event("budget_replenished", state.tick, server.id, server.instance_number))


# Põe o servidor para disputar CPU (Pronta) ou o tira da disputa (Ociosa). Sem poder atender,
# as aperiódicas dele que estavam em CPUs saem delas e esperam por ele ("Em atendimento").
# Se a capacidade não dá para todas as que estão executando, as excedentes também saem.
def update_server_state(state, server):
    able = can_serve(state, server)
    if able and server.state == IDLE:
        state.change_state(server, READY)
        state.reschedule_needed = True
        if server.server_type == SPORADIC_SERVER and server.active_start is None:
            server.active_start = state.tick
            server.consumed = 0
    elif not able and is_competing(server):
        for job in running_jobs(server):
            state.change_state(job, BOUND)
            state.reschedule_needed = True
        state.change_state(server, IDLE)
        if server.server_type == SPORADIC_SERVER:
            end_active_interval(state, server)

    if able and server.server_type != BACKGROUND:
        running = sorted(running_jobs(server), key=job_order)
        for job in running[server.capacity:]:
            state.change_state(job, BOUND)
            state.reschedule_needed = True
    update_running_label(state, server)


# Estado mostrado do servidor que disputa CPU: Executando se alguma aperiódica dele está
# numa CPU, senão Pronta.
def update_running_label(state, server):
    if not is_competing(server):
        return
    wanted = RUNNING if len(running_jobs(server)) > 0 else READY
    if server.state != wanted:
        state.change_state(server, wanted)


# Servidor esporádico: fecha o intervalo ativo e agenda a reposição do que foi consumido nele.
def end_active_interval(state, server):
    if server.active_start is not None and server.consumed > 0:
        when = server.active_start + server.period
        server.replenishments.append([when, server.consumed])
        state.log.append(f"Server {server.id}: {server.consumed} unit(s) consumed since tick "
                         f"{server.active_start} will be replenished at tick {when}.")
    server.active_start = None
    server.consumed = 0


# Fila de aperiódicas na ordem de atendimento: EDF para quem tem prazo, depois FIFO
# para quem não tem (o prazo infinito fica no fim; state_order é a ordem de chegada).
def aperiodic_queue(state):
    queue = state.tasks_in(QUEUED)
    queue.sort(key=lambda job: (job.absolute_deadline, job.state_order))
    return queue


# O servidor tira a aperiódica da fila e passa a atendê-la (ela fica só com ele).
def take_job(state, server, job):
    state.change_state(job, BOUND)
    server.serving.append(job)
    state.log.append(f"Server {server.id} takes {job.id}({job.instance_number}) from the aperiodic queue "
                     f"at tick {state.tick}.")


# Executa 1 tick de uma aperiódica do servidor (ela já está numa CPU): gasta 1 unidade da
# capacidade global do servidor (o BS não tem capacidade).
def serve_one_tick(state, server, job):
    job.computational_time += 1
    if server.server_type != BACKGROUND:
        server.capacity -= 1
        if server.capacity == 0:
            state.result.events.append(Event("budget_exhausted", state.tick + 1, server.id, server.instance_number))
    if server.server_type == SPORADIC_SERVER:
        server.consumed += 1
