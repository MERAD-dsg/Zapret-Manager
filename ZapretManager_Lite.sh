#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# SSH-only frontend for existing OpenWrt services. No background processes.

usage() {
	cat <<'EOF'
Zapret Manager Lite (OpenWrt)
  zms-lite [menu]                интерактивное меню
  zms-lite status                статус всех служб и автозапуска
  zms-lite СЛУЖБА ДЕЙСТВИЕ       управление одной службой

Службы: zapret, zapret2, doh (https-dns-proxy)
Действия: status, start, stop, restart, enable, disable, edit
edit открывает /etc/config/… в vi; чтобы применить изменения, выполните restart.
enable/disable управляют только запуском при загрузке.
EOF
}

service_action() {
	local name init config
	case "$1" in
		zapret|zapret2) name="$1" ;;
		doh) name=https-dns-proxy ;;
		*) printf 'Неизвестная служба: %s\n' "$1" >&2; return 2 ;;
	esac
	case "$2" in
		status|start|stop|restart|enable|disable|edit) ;;
		*) printf 'Неизвестное действие: %s\n' "$2" >&2; return 2 ;;
	esac
	init="/etc/init.d/$name"
	[ -x "$init" ] || { printf '%s: служба не установлена\n' "$name" >&2; return 1; }
	if [ "$2" = edit ]; then
		config="/etc/config/$name"
		[ -f "$config" ] || { printf 'Конфигурация не найдена: %s\n' "$config" >&2; return 1; }
		vi "$config"
	else
		"$init" "$2"
	fi
}

show_status() {
	local name init rc
	for name in zapret zapret2 https-dns-proxy; do
		init="/etc/init.d/$name"
		if [ ! -x "$init" ]; then
			printf '%s: не установлен\n' "$name"
			continue
		fi
		printf '%s: ' "$name"
		if "$init" enabled >/dev/null 2>&1; then
			printf 'автозапуск включён\n'
		else
			printf 'автозапуск выключен или недоступен\n'
		fi
		# Older init scripts may lack status or return only an exit code.
		"$init" status
		rc=$?
		printf '  Код команды status: %s\n' "$rc"
	done
}

menu() {
	local number service action
	while :; do
		printf '\nZapret Manager Lite\n  s) Статус служб\n  1) Zapret\n  2) Zapret2\n  3) DNS over HTTPS\n  q) Выход\n> '
		IFS= read -r number || return 0
		case "$number" in
			s) show_status; continue ;;
			1) service=zapret ;;
			2) service=zapret2 ;;
			3) service=doh ;;
			q|'') return 0 ;;
			*) continue ;;
		esac
		printf '\n%s: 1) Статус  2) Пуск  3) Стоп  4) Перезапуск\n' "$service"
		printf '     5) Вкл. автозапуск  6) Выкл. автозапуск  7) Править конфиг  Enter) Назад\n> '
		IFS= read -r number || return 0
		case "$number" in
			1) action=status ;;
			2) action=start ;;
			3) action=stop ;;
			4) action=restart ;;
			5) action=enable ;;
			6) action=disable ;;
			7) action=edit ;;
			*) continue ;;
		esac
		service_action "$service" "$action" || printf 'Код возврата: %s\n' "$?" >&2
	done
}

case "$#:$1" in
	0:) if [ -t 0 ]; then menu; else usage; fi ;;
	1:menu) menu ;;
	1:status) show_status ;;
	1:-h|1:--help|1:help) usage ;;
	2:*) service_action "$1" "$2" ;;
	*) usage >&2; exit 2 ;;
esac
