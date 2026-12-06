"""Retrato da simulação em um instante: tarefas, CPUs, relógio e registros do gráfico."""
import random

from TCB import NEW, READY, RUNNING, SUSPENDED, FINISHED, REMOVED, QUEUED, BOUND, IDLE
from simulation_result import SIMULATION_LIMIT
from global_clock import get_clock
from choose_task import available_algorithms

# CPU simulada com vínculo bidirecional ao TCB que ocupa o processador.
class processor:
    def __init__(self, id):
        self.id = id
        self.task_running = None

    @property
    def current_job(self):
        occupant = self.task_running
        if occupant is not None and occupant.server_type is not None:
            return occupant.running_on[self]
        return occupant


# Cria IDs estáveis de 1 a N para manter a afinidade dos processadores.
def initialize_processors(num_cpus):
    processors = []
    for i in range(num_cpus):
        cpu = processor(i + 1)
        processors.append(cpu)
    return processors


# Preserva alocações válidas e ocupa somente CPUs necessárias às novas executantes.
def pair_cpus_tasks(state, running_tasks):
    running = set(running_tasks)
    for cpu in state.processors_list:
        task = cpu.current_job
        if task is not None and task not in running:
            state.release_cpu(task)

    free_cpus = (cpu for cpu in state.processors_list if cpu.task_running is None)
    for task in running_tasks:
        if task.processor is not None:
            continue
        cpu = next(free_cpus, None)
        if cpu is None:
            break
        state.assign_cpu(cpu, task)


# Estados de uma instância que ainda não terminou nem foi removida, na ordem de consulta
ACTIVE_STATES = (NEW, READY, RUNNING, SUSPENDED, QUEUED, BOUND, IDLE)


# Um retrato completo da simulação em um instante de tempo (uma "struct" copiada a cada tick).
#
# As instâncias ATIVAS (Nova, Pronta, Executando, Suspensa, Na fila) ficam em UMA lista (all_tasks).
# Cada instância tem um campo "state" (NEW, READY, RUNNING...). As "filas" não existem como
# listas: tasks_in(READY) devolve as instâncias que estão naquele estado, na ordem em que entraram.
# Toda mudança de estado passa por change_state().
#
# Instâncias encerradas saem de all_tasks para não pesar a varredura nem a cópia do estado.
# Só interessa lembrar de uma por tarefa (os eventos já ficam no "result"):
#   finished_tasks  ID -> a última instância finalizada da tarefa
#   removed_tasks   ID -> a instância cancelada mais antiga, quando o usuário removeu a tarefa
#
# As edições feitas pelo usuário estão em state_editor.py.
class simulation_state:
    def __init__(self, algorithm, processors_list, tasks, result):
        self.algorithm = algorithm
        self.processors_list = processors_list
        self.all_tasks = []
        self.finished_tasks = {}
        self.removed_tasks = {}
        self.next_order = 0
        for task in tasks:
            self.append_task(task)
        self.result = result
        # Mensagens deste estado, uma por linha: só as do próprio tick (ou da edição feita nele).
        # O log completo é a soma dos logs de todos os estados do histórico (Simulator.full_log);
        # assim voltar descarta as mensagens junto com o estado, sem copiar o log inteiro a cada tick.
        self.log = []
        self.random_state = random.getstate()
        # Eventos no limite de um tick são consumidos no próximo despacho,
        # antes de executar o intervalo que começa nesse mesmo instante.
        self.reschedule_needed = False
        self.priority_snapshot = {}

    # Instante atual: lê o relógio global do sistema (global_clock.py).
    # O estado não guarda um relógio próprio; o histórico de estados e o relógio andam juntos.
    @property
    def tick(self):
        return get_clock()

    # Acrescenta uma instância nova (estado NEW) à lista de tarefas.
    def append_task(self, task):
        task.state = NEW
        task.state_order = self.next_order
        self.next_order += 1
        self.all_tasks.append(task)

    # Lista as instâncias que estão em um estado, na ordem em que entraram nele.
    def tasks_in(self, wanted_state):
        found = [task for task in self.all_tasks if task.state == wanted_state]
        found.sort(key=lambda task: task.state_order)
        return found

    # Lista as instâncias ainda não concluídas (nem removidas) de uma tarefa.
    def active_instances(self, task_id):
        instances = []
        for wanted_state in ACTIVE_STATES:
            for task in self.tasks_in(wanted_state):
                if task.id == task_id:
                    instances.append(task)
        return instances

    # Muda o estado de uma instância. É o único lugar que faz isso.
    # Ao sair de uma CPU (qualquer mudança de estado), libera a CPU que ela ocupava.
    # Instâncias que terminam ou são removidas saem de all_tasks (ver finished_tasks e removed_tasks).
    # Uma aperiódica atendida por um servidor fica com ele enquanto alterna entre "Em
    # atendimento" e "Executando"; indo para qualquer outro estado, o servidor a solta.
    def change_state(self, task, new_state):
        self.release_cpu(task)
        if task.state in (BOUND, RUNNING) and new_state not in (BOUND, RUNNING):
            self.unbind(task)
        task.state = new_state
        task.state_order = self.next_order
        self.next_order += 1
        if new_state == FINISHED or new_state == REMOVED:
            self.archive(task)

    # Tira a instância de all_tasks e guarda só a que interessa lembrar de cada tarefa:
    # a última finalizada (maior número de instância) ou a cancelada mais antiga (menor número).
    def archive(self, task):
        if task in self.all_tasks:
            self.all_tasks.remove(task)
        if task.state == FINISHED:
            last = self.finished_tasks.get(task.id)
            if last is None or task.instance_number > last.instance_number:
                self.finished_tasks[task.id] = task
        else:
            first = self.removed_tasks.get(task.id)
            if first is None or task.instance_number < first.instance_number:
                self.removed_tasks[task.id] = task

    # Desliga a ligação entre uma aperiódica e o servidor que a atendia.
    def unbind(self, job):
        server = self.server_of(job)
        if server is not None:
            server.serving.remove(job)

    # Servidor que atende a aperiódica (None se nenhum a atende).
    def server_of(self, job):
        if job.server_type is not None or job.kind == "periodic":
            return None
        for server in self.all_tasks:
            if job in server.serving:
                return server
        return None

    # Diz se há alguém esperando por CPU: tarefa Pronta, ou aperiódica (já atendida ou na
    # fila) com algum servidor disputando CPU (um servidor sem capacidade não disputa).
    def has_waiting_work(self):
        if len(self.tasks_in(READY)) > 0:
            return True
        for job in self.tasks_in(BOUND):
            server = self.server_of(job)
            if server is not None and server.state in (READY, RUNNING):
                return True
        if len(self.tasks_in(QUEUED)) == 0:
            return False
        return any(task.server_type is not None and task.state in (READY, RUNNING) for task in self.all_tasks)

    # Diz se existe algum servidor no sistema (mesmo que ainda não tenha chegado).
    def has_servers(self):
        return any(task.server_type is not None for task in self.all_tasks)

    # A CPU aponta para quem ganhou a vaga. O servidor registra o pedido atendido naquela CPU.
    def assign_cpu(self, cpu, task):
        server = self.server_of(task)
        cpu.task_running = task if server is None else server
        task.processor = cpu
        if server is not None:
            server.running_on[cpu] = task

    # Libera uma execução. A mudança de estado do próprio servidor mantém as ligações dos pedidos.
    def release_cpu(self, task):
        cpu = task.processor
        if cpu is None:
            return
        occupant = cpu.task_running
        if occupant.server_type is not None:
            del occupant.running_on[cpu]
        cpu.task_running = None
        task.processor = None

    # Descarta uma instância futura cancelada: ela some do sistema sem deixar registro.
    def discard(self, task):
        self.release_cpu(task)
        self.all_tasks.remove(task)

    # Dados de apresentação (cor, prazos...) da tarefa com esse ID.
    def info_of(self, task_id):
        return next(info for info in self.result.tasks if info.id == task_id)

    # Diz se a tarefa com esse ID já foi removida pelo usuário.
    def is_removed(self, task_id):
        for info in self.result.tasks:
            if info.id == task_id:
                return info.removed_tick is not None
        return False

    # Escolhe a instância ativa mais antiga ou a última concluída para inspeção.
    # Devolve (instância, nome do estado).
    def current_task(self, task_id):
        # O número da instância mantém a ordem de criação mesmo após editar o ingresso.
        if self.is_removed(task_id):
            if task_id in self.removed_tasks:
                return self.removed_tasks[task_id], REMOVED
            if task_id in self.finished_tasks:
                return self.finished_tasks[task_id], REMOVED
        active = self.active_instances(task_id)
        if active:
            oldest = min(active, key=lambda task: task.instance_number)
            return oldest, oldest.state
        if task_id in self.finished_tasks:
            return self.finished_tasks[task_id], FINISHED
        raise ValueError(f"A tarefa {task_id} não existe no estado atual.")

    # Indica ausência de trabalho ativo ou futuro; suspensão não é conclusão.
    # Servidores não são trabalho: sozinhos não mantêm a simulação. (Instâncias na fila de
    # aperiódicas contam: sempre há um servidor, nem que seja o background assumido.)
    @property
    def is_finished(self):
        for task in self.all_tasks:
            if task.server_type is None:
                return False
        return True

    # Detecta espera exclusiva por retomada manual, sem liberação futura pendente.
    @property
    def is_blocked(self):
        has_suspended = len(self.tasks_in(SUSPENDED)) > 0
        has_other_work = False
        for task in self.all_tasks:
            if task.server_type is not None:
                continue
            if task.state in (NEW, READY, RUNNING, BOUND, QUEUED):
                has_other_work = True
        return has_suspended and not has_other_work

    # Agenda a próxima liberação por período, sem duplicar ou ultrapassar dez instâncias.
    def enqueue_next_instance(self, task):
        # Só a tarefa periódica cria as próximas instâncias aos poucos. Aperiódica tem uma só
        # e as da esporádica já existem desde o início.
        # O servidor também é uma instância só (ver servers.py).
        if task.period <= 0 or task.server_type is not None:
            return None
        if task.instance_number >= SIMULATION_LIMIT or self.is_removed(task.id):
            return None
        next_number = task.instance_number + 1
        # Uma edição ou admissão manual pode já ter agendado a próxima liberação.
        last_finished = self.finished_tasks.get(task.id)
        if last_finished is not None and last_finished.instance_number >= next_number:
            return None
        for other in self.all_tasks:
            if other.id == task.id and other.instance_number == next_number:
                return None
        next_instance = task.create_next_instance()
        self.append_task(next_instance)
        return next_instance

    # Atualiza somente os metadados correntes usados pelo desenho.
    def refresh_result(self):
        self.result.algorithm = self.algorithm
        self.result.num_cpus = len(self.processors_list)
        self.result.current_suspended = [(task.id, task.instance_number)
                                         for task in self.tasks_in(SUSPENDED)]

    # Consulta o registro compartilhado, sem nomes concretos fixos na interface.
    @property
    def algorithm_options(self):
        return available_algorithms()
