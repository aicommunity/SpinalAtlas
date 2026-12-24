"""Типы задач: что система умеет считать. Новый тип добавляется описанием Task и регистрацией."""
from .base import Context, Task, TaskCancelled, all_tasks, get, register, schema

__all__ = ["Context", "Task", "TaskCancelled", "all_tasks", "get", "register", "schema"]
