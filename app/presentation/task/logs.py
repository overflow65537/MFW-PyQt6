"""A receiver per binding also rejects deliveries already queued before disconnect."""

from PySide6.QtCore import QObject, Signal, Slot


class _Subscription(QObject):
    def __init__(self, binding, store):
        super().__init__(binding)
        self.binding = binding
        self.store = store
        self.connections = (
            store.entry_added.connect(self.append),
            store.cleared.connect(self.clear),
            store.resized.connect(self.replay),
        )

    def detach(self):
        for connection in self.connections:
            QObject.disconnect(connection)
        self.deleteLater()

    @Slot(object)
    def append(self, entry):
        if self.binding.current is self:
            self.binding.added.emit(entry)

    @Slot()
    def replay(self):
        if self.binding.current is self:
            self.binding.reset.emit(self.store.entries)

    @Slot()
    def clear(self):
        if self.binding.current is self:
            self.binding.reset.emit(())


class RuntimeLogBinding(QObject):
    reset = Signal(object)
    added = Signal(object)

    def __init__(self, runtime, signals, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.current = None
        signals.active_runtime_changed.connect(self.bind)

    @Slot()
    def bind(self):
        store = self.runtime.logs
        if self.current is not None:
            if self.current.store is store:
                return
            old, self.current = self.current, None
            old.detach()
        self.current = _Subscription(self, store)
        self.current.replay()

    @property
    def visible_limit(self):
        return self.current.store.visible_limit

    def clear(self):
        if self.current and self.current.store is self.runtime.logs:
            self.current.store.clear()
