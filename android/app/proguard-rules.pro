# Правила для @Serializable уже есть в kotlinx-serialization-common.pro.
# Более широкие правила сохраняют лишние объекты Companion.

# Glance создаёт обработчики нажатий через рефлексию (RunCallbackAction).
# Правило библиотеки сохраняет имя класса, но R8 может удалить конструктор без аргументов.
# Без конструктора не работают переключение дня и ручное обновление виджета.
-keep class * extends androidx.glance.appwidget.action.ActionCallback {
    <init>();
}
