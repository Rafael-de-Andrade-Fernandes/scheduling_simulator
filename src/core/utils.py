"""Associação entre TCBs e CPUs preservando afinidade e eliminando vínculos obsoletos."""
import processor


# Cria IDs estáveis de 1 a N para manter a afinidade dos processadores.
def initialize_processors(num_cpus):
    processors = []
    for i in range(num_cpus):
        cpu = processor.processor(i + 1)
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
