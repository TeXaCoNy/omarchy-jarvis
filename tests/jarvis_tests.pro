QT += core gui quick quickcontrols2 network dbus testlib
CONFIG += c++17 testcase
TARGET = jarvis_tests
TEMPLATE = app

INCLUDEPATH += ../src

HEADERS += ../src/backend.h ../src/theme.h ../src/translator.h
SOURCES += jarvis_tests.cpp ../src/backend.cpp ../src/theme.cpp ../src/translator.cpp
