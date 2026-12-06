"""Relógio em ticks, liberações periódicas e aplicação de decisões por eventos."""
from utils import initialize_processors, pair_cpus_tasks
from extract_config import extract_system_parameters, extract_task_list
from choose_task import choose_task, draws, get_algorithm, normalize_algorithm
from copy import deepcopy
import random

from TCB import NEW, READY, RUNNING, SUSPENDED, FINISHED, QUEUED, BOUND, IDLE, make_instances
from task_fields import BACKGROUND
import servers
from schedulability import admit_tasks, check_state
from task_fields import PERIODIC, APERIODIC
from simulation_state import simulation_state
from state_editor import edit_state, priorities
from global_clock import advance_clock, set_clock, reset_clock
from task_fields import positive_integer, validate_changes
from simulation_result import Event, TaskInfo, SimulationResult, SIMULATION_LIMIT


# Lê o arquivo de configuração e confere se o sistema é válido.
# Avisos e notas vão para o log (lista de textos). Em caso de erro, levanta ValueError.
def load_system(file_path, log):
    algorithm, quantum, num_cpus = extract_system_parameters(file_path, log)
    task_list = extract_task_list(file_path, log)

    log.append(f"algorithm {algorithm}")
    log.append(f"quantum {quantum}")
    log.append(f"num_cpus {num_cpus}")

    return algorithm, quantum, num_cpus, task_list


# Confere uma tarefa antes de iniciar a simulação (a lista recebida não é alterada).
def check_task(task, seen_ids, seen_colors):
    if task.id in seen_ids or task.color in seen_colors:
        raise ValueError('Identificadores e cores precisam ser exclusivos por tarefa.')
    if task.deadline < 0 or (task.deadline == 0 and task.kind != APERIODIC) or task.duration <= 0 or task.arrival < 0:
        raise ValueError('A definição periódica contém um tempo ou identificador inválido.')


# Cria o estado do tick 0, com cópias das tarefas e uma CPU por identificador.
def start_simulation(algorithm, num_cpus, task_list):
    algorithm = normalize_algorithm(algorithm)
    num_cpus = positive_integer(num_cpus, 'Número de processadores')
    tasks = deepcopy(task_list)

    seen_ids = set()
    seen_colors = set()
    for task in tasks:
        # validate_changes normaliza os campos (ex.: cor em maiúsculas)
        for field, value in validate_changes(task, {}).items():
            setattr(task, field, value)
        check_task(task, seen_ids, seen_colors)
        seen_ids.add(task.id)
        seen_colors.add(task.color)

    # Os dados de apresentação vêm da definição da tarefa (antes de criar as instâncias).
    result = SimulationResult(algorithm, num_cpus, [TaskInfo(task) for task in tasks])
    # A tarefa esporádica já nasce com uma instância para cada instante listado.
    instances = []
    for task in tasks:
        instances.extend(make_instances(task))
    initial_state = simulation_state(
        algorithm=algorithm,
        processors_list=initialize_processors(num_cpus),
        tasks=instances,
        result=result,
    )
    return initial_state


# ---------- Etapas de um tick ----------

# Passo 1: tarefas Novas cuja chegada já aconteceu passam para Pronta (ou Suspensa)
# e já agendam a próxima instância. Aperiódicas e esporádicas vão para a fila de aperiódicas
# (QUEUED), de onde só um servidor pode retirá-las; se não houver servidor no sistema,
# vão para Pronta e concorrem direto com as periódicas.
def release_arrivals(state):
    while True:
        arrived = [task for task in state.tasks_in(NEW) if task.arrival <= state.tick]
        if len(arrived) == 0:
            break
        for task in arrived:
            if task.starts_suspended:
                state.change_state(task, SUSPENDED)
            elif task.server_type is not None:
                # O servidor começa ocioso; servers.start_of_tick dá a capacidade e o põe na disputa.
                state.change_state(task, IDLE)
            elif task.kind == PERIODIC or not state.has_servers():
                # Sem servidor no sistema, a aperiódica concorre direto com as periódicas.
                state.change_state(task, READY)
                state.reschedule_needed = True
            else:
                # Um pedido novo pode mudar a escolha de um servidor que já está executando.
                state.change_state(task, QUEUED)
                state.reschedule_needed = True
            state.result.events.append(Event("arrival", state.tick, task.id, task.instance_number))
            state.enqueue_next_instance(task)
            state.log.append(f"Task {task.id}({task.instance_number}) has arrived at tick {state.tick}.")


# Passo 2: marca (uma única vez) as instâncias que passaram do prazo.
# Estar atrasada é um evento: a tarefa continua na fila e pode terminar depois.
# Servidores não têm trabalho próprio, então não perdem prazo.
def check_deadlines(state):
    active_tasks = (state.tasks_in(READY) + state.tasks_in(RUNNING) + state.tasks_in(SUSPENDED)
                    + state.tasks_in(QUEUED) + state.tasks_in(BOUND))
    for task in active_tasks:
        if task.server_type is not None:
            continue
        if task.absolute_deadline <= state.tick and not task.is_late:
            state.log.append(f"SCHEADULING ERROR: Task {task.id}({task.instance_number}) has not completed its execution within its deadline at tick {state.tick}.")
            state.result.events.append(Event("deadline_miss", state.tick, task.id, task.instance_number))
            task.is_late = True


# Passo 3: chama o algoritmo em resposta a eventos ou mudanças de prioridade,
# inclusive quando uma reposição muda o prazo absoluto do servidor no EDF.
def schedule_if_needed(state):
    policy = get_algorithm(state.algorithm)
    if policy.tick_event is not None and policy.tick_event(state):
        state.reschedule_needed = True
    current_priorities = priorities(state)
    priority_changed = any(key in state.priority_snapshot and state.priority_snapshot[key] != signature
                           for key, signature in current_priorities.items())
    state.priority_snapshot = current_priorities
    if state.reschedule_needed or priority_changed:
        state.reschedule_needed = False
        schedule(state)


# Escolhe as instâncias que devem executar (uma por CPU, no máximo) e aplica as trocas.
#
# Disputam as CPUs as tarefas comuns (periódicas e aperiódicas sem servidor no sistema) e os
# servidores. Um servidor pode ganhar várias CPUs, uma para cada aperiódica que atende, até o
# limite da sua capacidade (servers.parallel_limit). A CPU aponta para o servidor, que
# guarda qual pedido está executando em cada CPU.
def schedule(state):
    state.log.append(f"A specific event triggered the scheduler in tick {state.tick}.")
    previously_running = tuple(task for task in state.tasks_in(RUNNING) if task.server_type is None)
    candidates = state.tasks_in(READY) + state.tasks_in(RUNNING)
    num_cpus = len(state.processors_list)

    # O gerador de números aleatórios faz parte do estado: voltar e avançar
    # de novo repete exatamente os mesmos sorteios.
    rng = random.Random()
    rng.setstate(state.random_state)
    draws.clear()

    # Tarefas comuns (as aperiódicas que um servidor atende não disputam sozinhas).
    regular = [task for task in candidates if task.server_type is None and state.server_of(task) is None]
    # Servidores na disputa. Os de background só usam CPU que sobrar (prioridade abaixo de todas).
    competing = [task for task in candidates if task.server_type is not None]
    background = [task for task in competing if task.server_type == BACKGROUND]
    competing = [task for task in competing if task.server_type != BACKGROUND]

    # Para cada servidor: quantas CPUs ainda pode ganhar e as aperiódicas dele ainda sem CPU.
    slots = {}
    waiting = {}
    for server in competing + background:
        slots[server.id] = servers.parallel_limit(server, num_cpus)
        waiting[server.id] = servers.ordered_jobs(server)
    queue = servers.aperiodic_queue(state)

    selected = []
    chosen_servers = []
    for group, with_regular in ((competing, True), (background, False)):
        while len(selected) < num_cpus:
            # Um servidor só entra se ainda tem vaga e aperiódica para pôr na CPU
            # (senão a CPU ficaria parada enquanto outra tarefa espera).
            pool = regular if with_regular else []
            pool = pool + [server for server in group
                           if slots[server.id] > 0 and (len(waiting[server.id]) > 0 or len(queue) > 0)]
            if len(pool) == 0:
                break
            chosen = choose_task(pool, state.algorithm, rng, state)
            if chosen.server_type is None:
                regular.remove(chosen)
                selected.append(chosen)
                continue
            # Para a vaga concedida ao servidor, compare o melhor pedido dele com a fila.
            # O vínculo só dá preferência em caso de empate de prazo.
            slots[chosen.id] -= 1
            pending = waiting[chosen.id]
            if pending and (not queue or pending[0].absolute_deadline <= queue[0].absolute_deadline):
                job = pending.pop(0)
            else:
                job = queue.pop(0)
                servers.take_job(state, chosen, job)
            selected.append(job)
            if chosen not in chosen_servers:
                chosen_servers.append(chosen)
    state.random_state = rng.getstate()

    running_servers = tuple(task for task in state.tasks_in(RUNNING) if task.server_type is not None)
    record_draws(state, selected + chosen_servers, previously_running + running_servers)

    # Se a escolha é a mesma de antes, não mexe nas filas nem nas CPUs.
    if set(selected) == set(previously_running):
        return
    apply_selection(state, selected, previously_running)


# Registra um evento por tarefa que começou a executar após vencer um sorteio na rodada.
def record_draws(state, selected, previously_running):
    recorded = set()
    for winner, loser in draws:
        if (winner in selected and loser not in selected
                and winner not in previously_running and winner not in recorded):
            state.result.events.append(Event("draw", state.tick, winner.id, winner.instance_number))
            recorded.add(winner)


# Tira da CPU quem perdeu a vaga, coloca para executar quem ganhou e liga tarefas às CPUs.
# A aperiódica de um servidor que perde a CPU continua com ele ("Em atendimento").
def apply_selection(state, selected, previously_running):
    for task in previously_running:
        if task not in selected:
            if state.server_of(task) is not None:
                state.change_state(task, BOUND)
            else:
                state.change_state(task, READY)
    for task in selected:
        if task not in previously_running:
            state.change_state(task, RUNNING)
    pair_cpus_tasks(state, selected)
    for server in servers.servers_in(state):
        servers.update_running_label(state, server)


# Passo 4: cada CPU executa 1 tick. Devolve duas linhas, uma posição por CPU:
#   tick_row    a instância que executou (None = CPU parada)
#   server_row  o servidor que emprestou a CPU à aperiódica (None = não era um servidor)
def execute_tick(state):
    tick_row = []
    server_row = []
    for cpu in state.processors_list:
        task = cpu.current_job
        if task is None:
            tick_row.append(None)
            server_row.append(None)
            state.log.append(f"Processor: {cpu.id}: No task is running at tick {state.tick} -> {state.tick + 1}.")
            continue

        occupant = cpu.task_running
        if occupant.server_type is not None:
            tick_row.append(execute_served_job(state, cpu, occupant, task))
            server_row.append((occupant.id, occupant.instance_number))
            continue
        server_row.append(None)
        tick_row.append((task.id, task.instance_number))
        state.log.append(f"Processor {cpu.id}: Task {task.id}({task.instance_number}) is running at tick {state.tick} -> {state.tick + 1}.")
        task.computational_time += 1

        if task.computational_time >= task.duration:
            finish_task(state, task)
    return tick_row, server_row


# Executa 1 tick de uma aperiódica atendida por um servidor. Devolve o que a CPU executou.
def execute_served_job(state, cpu, server, job):
    servers.serve_one_tick(state, server, job)
    state.log.append(f"Processor {cpu.id}: Task {job.id}({job.instance_number}) is running on server "
                     f"{server.id} at tick {state.tick} -> {state.tick + 1}.")
    if job.computational_time >= job.duration:
        finish_task(state, job)
    return (job.id, job.instance_number)


# Termina uma instância: o estado vira FINISHED e a CPU é liberada.
def finish_task(state, task):
    state.result.events.append(Event("finish", state.tick + 1, task.id, task.instance_number))
    state.change_state(task, FINISHED)
    if state.has_waiting_work():
        state.reschedule_needed = True
    if task.kind == PERIODIC and task.instance_number == SIMULATION_LIMIT:
        state.log.append(f"Task {task.id}({task.instance_number}) has executed {SIMULATION_LIMIT} times and has reached the simulation limit at tick {state.tick} -> {state.tick + 1}.")


# Constrói o próximo estado (tick + 1) sem modificar o estado recebido nem o histórico.
def scale(current_state):
    if current_state.is_finished:
        return current_state

    # Uma única cópia preserva os vínculos entre tarefas, servidores e processadores.
    state = deepcopy(current_state)
    result = state.result
    # O log do novo estado começa vazio: guarda só as mensagens deste tick.
    state.log = []

    state.log.append(f"==================== TICK: {state.tick} ===================")

    release_arrivals(state)
    servers.start_of_tick(state)
    check_deadlines(state)
    schedule_if_needed(state)
    tick_row, server_row = execute_tick(state)
    servers.end_of_tick(state)

    # Registra o que aconteceu neste tick para o gráfico de Gantt
    result.timeline.append(tick_row)
    result.server_timeline.append(server_row)
    result.suspended_timeline.append([(task.id, task.instance_number)
                                      for task in state.tasks_in(SUSPENDED)])
    advance_clock()
    result.total_ticks = state.tick
    state.refresh_result()
    return state


# Guarda o histórico da simulação e é a única interface usada pela janela e pelo console.
#
#   history[t] é o estado no tick t; o último é o estado atual
#   (parecido com um vetor de structs em C, uma cópia por tick).
#
# Avançar calcula um novo estado e o acrescenta ao fim; voltar descarta o último.
# O instante atual não fica dentro do estado: é o relógio global (global_clock.py).
# Avançar soma 1 a ele e voltar o acompanha (history[t] é sempre o estado do instante t).
# Voltar e avançar de novo dá o mesmo resultado, porque o estado guarda também o gerador
# de números aleatórios (os sorteios de desempate se repetem).
#
# reject_unschedulable: se verdadeiro, tarefas que reprovam no teste de escalonabilidade não
# entram no sistema (ao carregar o arquivo ou ao incluir/editar pela janela). Se falso, o
# teste roda e só avisa. rejected guarda as mensagens das tarefas recusadas no último load.
class Simulator:
    def __init__(self, reject_unschedulable=True):
        self.history = []
        self.reject_unschedulable = reject_unschedulable
        self.rejected = []

    # Esquece a simulação carregada.
    def reset(self):
        self.history = []
        reset_clock()

    # Diz se já existe uma configuração carregada.
    def is_loaded(self):
        return len(self.history) > 0

    # Estado atual (o último do histórico).
    def current(self):
        return self.history[-1]

    # Lê o arquivo de configuração e cria o estado do tick 0.
    # Em caso de erro, levanta ValueError com o log e o motivo do erro.
    def load(self, file_path):
        log = []
        reset_clock()
        try:
            algorithm, quantum, num_cpus, task_list = load_system(file_path, log)
            # Teste de escalonabilidade antes de aceitar cada tarefa (projeto B, item 3)
            task_list, self.rejected = admit_tasks(task_list, algorithm, num_cpus, log,
                                                   self.reject_unschedulable)
            state = start_simulation(algorithm, num_cpus, task_list)
        except ValueError as error:
            self.history = []
            reset_clock()
            raise ValueError("\n".join(log + [str(error)]))
        state.log = log
        self.history = [state]

    # Simula mais um tick (não faz nada se a simulação já terminou). Devolve o novo estado atual.
    def step_forward(self):
        if not self.current().is_finished:
            self.history.append(scale(self.current()))
        return self.current()

    # Diz se existe um tick anterior para onde voltar.
    def can_step_back(self):
        return len(self.history) > 1

    # Resultado do teste de escalonabilidade do sistema no instante atual (texto para a janela).
    def schedulability_text(self):
        result = check_state(self.current())
        verdict = "aprovado" if result.ok else "REPROVADO"
        return f"Teste de escalonabilidade: {verdict} ({result.text})"

    # Junta as mensagens de todos os estados do histórico, em ordem (o log completo da simulação).
    def full_log(self):
        lines = []
        for state in self.history:
            lines.extend(state.log)
        return lines

    # Descarta o último tick e devolve o estado anterior, sem recalculá-lo.
    def step_back(self):
        if self.can_step_back():
            self.history.pop()
            # O estado no índice t é o do instante t: o relógio global volta junto.
            set_clock(len(self.history) - 1)
        return self.current()

    # Avança até a simulação terminar (ou parar numa suspensão manual que só o usuário retoma).
    def run_to_end(self):
        while not self.current().is_finished and not self.current().is_blocked:
            self.step_forward()
        return self.current()

    # Aplica uma edição (ver state_editor.edit_state) ao estado atual.
    # Se for inválida, levanta ValueError e nada muda. Editar não cria um tick novo.
    def edit(self, **changes):
        edited = edit_state(self.current(), reject_unschedulable=self.reject_unschedulable, **changes)
        self.history[-1] = edited
        return edited
