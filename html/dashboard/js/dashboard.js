(function (window, $) {
    'use strict';

    var api = window.DashboardApi;
    var demo = new URLSearchParams(window.location.search).get('demo') === '1';
    var provider;
    var colors;
    var seriesInfo = {
        opened: { label: 'Открыто', color: 'primary' },
        finished: { label: 'Завершено', color: 'success' },
        sessionBans: { label: 'Забанено', color: 'error' },
        accountBans: { label: 'Баны аккаунтов', color: 'error' },
        sent: { label: 'SENT', color: 'primary' },
        delivered: { label: 'DELIVERED', color: 'success' },
        undelivered: { label: 'UNDELIVERED', color: 'warning' },
        failed: { label: 'FAILED', color: 'error' },
        accountErrors: { label: 'account.error', color: 'error' },
        sessionErrors: { label: 'session.error', color: 'error' },
        accountsUploaded: { label: 'Загружено аккаунтов', color: 'primary' },
        uploadsReg: { label: 'Загружено reg', color: 'primary' },
        uploadsLoad: { label: 'Загружено load', color: 'primary' },
        uploadsHash: { label: 'Загружено hash', color: 'primary' },
        accountsCreated: { label: 'Сохранено аккаунтов в БД', color: 'success' },
        accountsUpdated: { label: 'Обновлено аккаунтов в БД', color: 'warning' },
        accountFileDeleteErrors: { label: 'account.file.delete.error', color: 'primary' },
        accountFileUploadErrors: { label: 'account.file.upload.error', color: 'warning' },
        closed: { label: 'Завершено сессий (включая баны)', color: 'success' }
    };
    function uploadMetric(key, script) {
        return {
            key: key, label: seriesInfo[key].label, tone: 'blue', icon: 'upload',
            description: 'Успешные загрузки через внешний API с сохранением аккаунта в БД. ' +
                'В момент сохранения имя архива заполнено, а Info 7 точно равно «' + script + '». ' +
                'Повторные загрузки учитываются отдельно. Обычные правки аккаунта исключены.'
        };
    }

    var metrics = [
        { key: 'accountsUploaded', label: 'Загружено аккаунтов', tone: 'blue', icon: 'upload',
            description: 'Успешные загрузки основного архива из внешнего и административного API, записанные как account.file.upload. ' +
                'Считаются операции, включая повторные загрузки, а не уникальные аккаунты. Профиль не учитывается. ' +
                'Факт загрузки независим от сохранения аккаунта в БД; последующий сбой профиля или БД его не отменяет.' },
        uploadMetric('uploadsReg', 'reg'),
        uploadMetric('uploadsLoad', 'load'),
        uploadMetric('uploadsHash', 'hash'),
        { key: 'accountsCreated', label: 'Сохранено аккаунтов в БД', tone: 'teal', icon: 'database-plus',
            description: 'Создания новых строк аккаунтов по сохранённым account.create, включая старые записи с пустым context. ' +
                'Создание записи в БД не подтверждает загрузку файла.' },
        { key: 'accountsUpdated', label: 'Обновлено аккаунтов в БД', tone: 'blue', icon: 'database-edit',
            description: 'Сохранённые account.update из внешней загрузки, административного PUT без status и обоих hash-маршрутов, ' +
                'включая старые записи с пустым context. Считаются события обновления, а не уникальные аккаунты; ' +
                'обновление записи в БД не подтверждает загрузку архива.' },
        { key: 'accountBans', label: 'Баны аккаунтов', tone: 'red', icon: 'account-off', negative: true,
            description: 'Зарегистрированные переходы аккаунтов в BANNED. Не каждый бан сессии приводит к бану аккаунта.' },
        { key: 'accountErrors', label: 'Ошибки операций с аккаунтами в БД', tone: 'red', icon: 'alert-circle-outline', negative: true,
            description: 'Операции с общим account.error из административного и внешнего API, включая сбои чтения, валидации и других этапов. ' +
                'Это не только SQL-ошибки. Старые файловые и профильные ошибки остаются в этой группе и не переносятся в новые файловые категории. ' +
                'Ошибка после сохранения аккаунта может сопровождаться HTTP 201.' },
        { key: 'accountFileDeleteErrors', label: 'Ошибки удаления файлов аккаунтов', tone: 'red', icon: 'file-remove-outline', negative: true,
            description: 'Операции категории account.file.delete.error из административного и внешнего API: сбои удаления основного архива ' +
                'и отказы явного удаления, включая 404. Несколько ошибок файлов одного запроса в этой категории считаются одной операцией. ' +
                'Отсутствующий архив при автоматической очистке и профильные действия не учитываются. ' +
                'Один запрос может попасть в несколько категорий ошибок; их сумма не равна числу уникальных неуспешных запросов.' },
        { key: 'accountFileUploadErrors', label: 'Ошибки загрузки аккаунтов', tone: 'red', icon: 'file-upload-outline', negative: true,
            description: 'Операции категории account.file.upload.error из административного и внешнего API: ошибки проверки, чтения, записи ' +
                'или закрытия основного архива. Несколько ошибок одного запроса в этой категории считаются одной операцией; профиль не учитывается. ' +
                'Один запрос может попасть в несколько категорий ошибок; их сумма не равна числу уникальных неуспешных запросов.' },
        { key: 'opened', label: 'Открыто сессий', tone: 'blue', icon: 'play-circle-outline',
            description: 'Успешные открытия рабочих сессий за выбранный период.' },
        { key: 'closed', label: 'Завершено сессий (включая баны)', tone: 'teal', icon: 'check-circle-outline',
            description: 'Серверный показатель closed: записанные завершения FINISHED и баны BANNED за период. ' +
                'Автоматические завершения уже включены и повторно не прибавляются. Считаются события, а не уникальные сессии.' },
        { key: 'sessionErrors', label: 'Сбои операций с сессиями', tone: 'red', icon: 'alert-outline', negative: true,
            description: 'Операции start, finish и ban с зарегистрированным session.error.' },
        { key: 'sent', label: 'Подтверждено отправок', tone: 'blue', icon: 'send',
            description: 'Первые сохранённые подтверждения SENT, DELIVERED или UNDELIVERED в истории выбранного пользователя журнала; для всех пользователей — во всей истории.' },
        { key: 'delivered', label: 'Подтверждено доставок', tone: 'teal', icon: 'check-all',
            description: 'Первые сохранённые подтверждения доставки в истории выбранного пользователя журнала; для всех пользователей — во всей истории. Учитываются подтверждения, попавшие в выбранный период.' }
    ];
    var selectedUserId = null;
    var selectedGeoKey = 'all';
    var geosLoaded = false;
    var snapshot;
    var currentUser;
    var detailsWindow;
    var resizeObserver;
    var resizeTimer;
    var liveTimer;
    var liveSnapshot = null;
    var requests = { summary: null, live: null, users: null, geos: null };
    var revisions = { summary: 0, live: 0, users: 0, geos: 0 };
    var summaryBusy = false;
    var usersLoaded = false;
    var disposed = false;
    var authBlocked = false;
    var identity;
    var summaryKey = null;
    var draftDates = {};
    var demoScript;
    var coverageGroups = {
        lifecycle: { label: 'Сессии и баны', keys: ['opened', 'finished', 'sessionBans', 'accountBans', 'autoFinished', 'closed'] },
        messageEvents: { label: 'События сообщений', keys: ['sent', 'delivered', 'undelivered', 'failed'] },
        accountErrors: { label: 'Ошибки операций с аккаунтами в БД', keys: ['accountErrors'] },
        sessionErrors: { label: 'Сбои операций с сессиями', keys: ['sessionErrors'] },
        accountEvents: { label: 'Загрузка и сохранение аккаунтов', keys: ['accountsUploaded', 'accountsCreated', 'accountsUpdated'] },
        uploadScripts: { label: 'Загрузки по скриптам', keys: ['uploadsReg', 'uploadsLoad', 'uploadsHash'] },
        accountFileUploadErrors: { label: 'Ошибки загрузки аккаунтов', keys: ['accountFileUploadErrors'] },
        accountFileDeleteErrors: { label: 'Ошибки удаления файлов аккаунтов', keys: ['accountFileDeleteErrors'] }
    };

    function badgeColors() {
        var result = {};
        ['primary', 'success', 'warning', 'error'].forEach(function (name) {
            var badge = $('<span class="k-badge k-badge-solid k-badge-' + name + '" aria-hidden="true"></span>')
                .css({ position: 'absolute', visibility: 'hidden' }).appendTo(document.body);
            result[name] = badge.css('background-color');
            badge.remove();
        });
        return result;
    }

    function encode(value) {
        return kendo.htmlEncode(value === null || value === undefined ? '—' : String(value));
    }

    function number(value) {
        return value === null || value === undefined ? '—' : value.toLocaleString('ru-RU');
    }

    function percent(value) {
        return value === null || value === undefined ? '—' : value.toLocaleString('ru-RU', { maximumFractionDigits: 1 }) + '%';
    }

    function displayDate(date) {
        return date.slice(8, 10) + '.' + date.slice(5, 7) + '.' + date.slice(0, 4) + ' ' + date.slice(11, 16);
    }

    function pickerDate(date) {
        var value = new Date(date);
        // Picker wall-clock fields represent UTC, independent of the browser's offset.
        return new Date(value.getUTCFullYear(), value.getUTCMonth(), value.getUTCDate(),
            value.getUTCHours(), value.getUTCMinutes(), value.getUTCSeconds());
    }

    function readDate(selector, optional) {
        var input = $(selector);
        var raw = Object.prototype.hasOwnProperty.call(draftDates, input.attr('id'))
            ? draftDates[input.attr('id')] : input.val();
        raw = raw.trim();
        if (!raw) {
            if (optional) return null;
            throw new RangeError('Укажите начало периода.');
        }
        // Parse wall-clock text as UTC, not as a potentially missing local DST hour.
        var parts = /^(\d{2})\.(\d{2})\.(\d{4}) (\d{2}):(\d{2})$/.exec(raw);
        if (parts) {
            var day = Number(parts[1]), month = Number(parts[2]), year = Number(parts[3]);
            var hour = Number(parts[4]), minute = Number(parts[5]);
            var value = new Date(Date.UTC(year, month - 1, day, hour, minute));
            if (value.getUTCFullYear() === year && value.getUTCMonth() === month - 1 &&
                    value.getUTCDate() === day && value.getUTCHours() === hour && value.getUTCMinutes() === minute) {
                return value.toISOString();
            }
        }
        throw new RangeError('Проверьте ' + (optional ? 'окончание' : 'начало') + ' периода: нужен формат ДД.ММ.ГГГГ ЧЧ:ММ.');
    }

    function showError(error, validation) {
        $('#dashboard-error').prop('hidden', false).attr('data-kind', validation ? 'validation' : 'runtime')
            .text(error.message + (snapshot ? ' Ниже показаны ранее загруженные данные за предыдущий корректный период.' : ''));
        if (!(error instanceof RangeError) && !(error instanceof api.ApiError)) console.error('Dashboard:', error);
    }

    function metricChange(metric) {
        if (!snapshot) return { text: 'Нет данных', tone: 'neutral', comparison: '' };
        var value = snapshot.totals[metric.key];
        var previous = snapshot.previous[metric.key];
        if (value === null) return { text: 'Нет полного учёта', tone: 'neutral', comparison: '' };
        if (previous === null) return { text: 'Сравнение недоступно', tone: 'neutral', comparison: '' };
        var difference = value - previous;
        if (!difference) return { text: 'Без изменений', tone: 'neutral' };
        var rising = difference > 0;
        return {
            text: previous ? (rising ? '↑ ' : '↓ ') + percent(Math.abs(difference / previous * 100)) : '+' + number(value),
            tone: rising === Boolean(metric.negative) ? 'negative' : 'positive'
        };
    }

    function renderMetrics() {
        var template = kendo.template(
            '<button type="button" class="dashboard-metric dashboard-tone-#: tone #" data-metric="#: key #" ' +
                'aria-label="#: label #: #: value #. Открыть график за период">' +
                '<span class="dashboard-metric-top"><span>#: label #</span>' +
                    '<span class="dashboard-metric-icon"><i class="mdi mdi-#: icon #" aria-hidden="true"></i></span></span>' +
                '<span class="dashboard-metric-value">#: value #</span>' +
                '<span class="dashboard-metric-bottom"><span class="dashboard-change dashboard-change-#: changeTone #">#: change #</span>' +
                    '<span>#: comparison #</span></span>' +
            '</button>'
        );
        $('#dashboard-metrics').html(metrics.map(function (metric) {
            var change = metricChange(metric);
            return template($.extend({}, metric, {
                value: number(snapshot ? snapshot.totals[metric.key] : null), change: change.text,
                changeTone: change.tone, comparison: change.comparison === '' ? '' : 'к предыдущему периоду'
            }));
        }).join(''));
        $('#dashboard-metrics button').prop('disabled', !snapshot || summaryBusy || authBlocked);
    }

    function chartSeries(keys) {
        return keys.map(function (key) {
            var info = seriesInfo[key];
            return {
                name: info.label, field: key, categoryField: 'label', type: 'column',
                color: colors[info.color], missingValues: 'gap'
            };
        });
    }

    function updateChart(selector, data, series, extra) {
        var options = $.extend(true, {
            transitions: false,
            chartArea: { background: 'transparent', height: 270, margin: { top: 12, right: 12, bottom: 0, left: 0 } },
            legend: { position: 'bottom', labels: { font: '11px Arial', color: '#718298' } },
            dataSource: { data: data },
            series: series,
            seriesDefaults: { border: { width: 0 }, overlay: { gradient: 'none' }, gap: 1.4, spacing: 0.35, missingValues: 'gap' },
            categoryAxis: {
                field: 'label', line: { visible: false }, majorGridLines: { visible: false },
                majorTicks: { visible: false },
                labels: { font: '10px Arial', color: '#8b99ac', step: Math.max(1, Math.ceil(data.length / 12)) }
            },
            valueAxis: {
                min: 0, line: { visible: false }, majorTicks: { visible: false },
                majorGridLines: { color: '#edf1f6', dashType: 'dash' },
                labels: { font: '10px Arial', color: '#8b99ac', format: 'n0' }
            },
            tooltip: {
                visible: true,
                template: function (event) {
                    return encode(event.category) + '<br />' + encode(event.series.name) + ': <strong>' + number(event.dataItem[event.series.field]) + '</strong>';
                }
            },
            seriesClick: function (event) {
                if (snapshot && !summaryBusy && event.dataItem[event.series.field] !== null) openInterval(event.dataItem);
            }
        }, extra || {});
        var chart = $(selector).data('kendoChart');
        if (chart) chart.setOptions(options);
        else $(selector).kendoChart(options);
        if (selector !== '#dashboard-metric-chart') {
            var note = $(selector).siblings('.dashboard-chart-state');
            if (!note.length) note = $('<p class="dashboard-chart-state" role="status"></p>').insertAfter(selector);
            var values = [];
            data.forEach(function (point) { series.forEach(function (item) { values.push(point[item.field]); }); });
            var unknown = values.filter(function (value) { return value === null; }).length;
            note.text(!snapshot ? 'Данные ещё не загружены.' : !data.length ? 'Пустой период.' :
                unknown === values.length ? 'Нет данных учёта для выбранного периода.' :
                    unknown ? 'Учёт неполный: неизвестные интервалы не показаны как нули.' : '');
        }
    }

    function renderCharts() {
        var trend = snapshot ? snapshot.trend : [];
        var sessions = chartSeries(['opened', 'finished', 'sessionBans', 'sessionErrors']);
        sessions[2].color = '#333333';
        sessions[3].color = '#C62828';
        updateChart('#dashboard-sessions-chart', trend, sessions);
        updateChart('#dashboard-messages-chart', trend, chartSeries(['sent', 'delivered', 'undelivered', 'failed']));
        var accounts = chartSeries(['accountsUploaded', 'accountsCreated', 'accountsUpdated',
            'accountErrors', 'accountFileUploadErrors', 'accountFileDeleteErrors']);
        accounts[3].color = '#8B0000';
        accounts[4].color = '#C62828';
        accounts[5].color = '#EF5350';
        updateChart('#dashboard-accounts-chart', trend, accounts);
    }

    function openDetails(title, content) {
        if (!detailsWindow) {
            detailsWindow = $('#dashboard-details').kendoWindow({
                title: title, modal: true, visible: false, resizable: false,
                width: Math.min(650, window.innerWidth - 32), actions: ['Close'], animation: false
            }).data('kendoWindow');
        }
        kendo.destroy($('#dashboard-details').children());
        detailsWindow.title(title);
        detailsWindow.setOptions({ width: Math.min(650, window.innerWidth - 32) });
        detailsWindow.content('<div class="dashboard-modal">' + content + '</div>').center().open();
        return detailsWindow;
    }

    function openInterval(point) {
        if (!point || !snapshot || summaryBusy) return;
        var caption = point.fromAt && point.toAt ? displayDate(point.fromAt) + ' — ' + displayDate(point.toAt) + ' UTC' :
            displayDate(point.key) + ' UTC · ' + (snapshot.granularity === 'hour' ? 'час' : 'день');
        openDetails('Показатели интервала', '<p>' + encode(caption + ' · ' + snapshot.scopeLabel) + '</p><dl>' +
            Object.keys(seriesInfo).map(function (key) {
                return '<dt>' + encode(seriesInfo[key].label) + '</dt><dd>' + number(point[key]) + '</dd>';
            }).join('') + '</dl><p class="dashboard-modal-note">' + (demo ? 'ДЕМО. ' : '') +
            '«—» означает неизвестный учёт. Граничные интервалы учитываются только в пределах выбранного периода.</p>');
    }

    function openMetric(key) {
        var metric = metrics.filter(function (item) { return item.key === key; })[0];
        if (!metric || !snapshot || summaryBusy) return;
        openDetails(metric.label,
            '<p>' + encode(metric.description) + '</p><div class="dashboard-modal-value">' + number(snapshot.totals[key]) + '</div>' +
            '<p class="dashboard-modal-note">' + encode(rangeCaption() + ' · ' + snapshot.scopeLabel + (demo ? ' · ДЕМО' : '')) + '</p>' +
            '<p class="dashboard-modal-note">' + encode(metricCoverage(key)) + '</p>' +
            '<div id="dashboard-metric-chart"></div>');
        updateChart('#dashboard-metric-chart', snapshot.trend, chartSeries([key]), {
            legend: { visible: false }, seriesClick: function () {}
        });
        detailsWindow.center();
    }

    function resizeCharts() {
        window.clearTimeout(resizeTimer);
        resizeTimer = window.setTimeout(function () {
            $('#dashboard-content .dashboard-chart:visible').each(function () {
                var chart = $(this).data('kendoChart');
                if (chart) chart.resize();
            });
            if (detailsWindow && detailsWindow.wrapper.is(':visible')) {
                detailsWindow.setOptions({ width: Math.min(650, window.innerWidth - 32) });
                detailsWindow.center();
                kendo.resize($('#dashboard-details'));
            }
        }, 80);
    }

    function rangeCaption() {
        return displayDate(snapshot.startAt) + ' — ' + displayDate(snapshot.effectiveEndAt) + ' UTC';
    }

    function coverageReason(group, previous) {
        var code = previous ? group.previousReason : group.currentReason;
        if (code === 'missing_upload_snapshot') return 'для части загрузок в журнале нет данных об Info 7 или имени архива';
        return code === 'missing_operation_id' ? 'есть записи ошибок без идентификатора операции' :
            'события нельзя надёжно посчитать по сохранённым записям';
    }

    function coverageParts(group) {
        var parts = [];
        if (group.currentState !== 'recorded') parts.push('выбранный период — ' + coverageReason(group, false));
        if (group.previousState !== 'recorded') parts.push('сравнение — ' + coverageReason(group, true));
        return parts;
    }

    function metricCoverage(key) {
        var note = $('#dashboard-history-note').text();
        if (!snapshot || !snapshot.coverage) return note;
        var name = Object.keys(coverageGroups).filter(function (group) {
            return coverageGroups[group].keys.indexOf(key) !== -1;
        })[0];
        var group = name && snapshot.coverage[name];
        var parts = group ? coverageParts(group) : [];
        return note + (parts.length ? ' Неполный учёт: ' + parts.join('; ') + '. Неизвестные значения обозначены «—».' : '');
    }

    function renderCoverage() {
        var items = [];
        if (snapshot && snapshot.coverage && !demo) Object.keys(coverageGroups).forEach(function (name) {
            var group = snapshot.coverage[name];
            var parts = coverageParts(group);
            if (parts.length) items.push('<li>' + encode(coverageGroups[name].label + ': ' + parts.join('; ')) + '.</li>');
        });
        $('#dashboard-coverage').prop('hidden', !items.length).html(items.length ?
            '<strong>Неизвестный или неполный учёт.</strong> «—» не означает ноль.' +
            '<ul>' + items.join('') + '</ul>' : '');
    }

    function cancelRequest(channel) {
        revisions[channel] += 1;
        var previous = requests[channel];
        requests[channel] = null;
        if (previous) previous.abort();
        return revisions[channel];
    }

    function requestCurrent(channel, revision) {
        return !disposed && !authBlocked && revisions[channel] === revision;
    }

    function setSummaryLoading(loading) {
        summaryBusy = loading;
        $('#dashboard-summary, #dashboard-trends').attr('aria-busy', String(loading));
        $('#dashboard-metrics button').prop('disabled', loading || !snapshot || authBlocked);
        $('#dashboard-summary-state').text(loading ? 'Загрузка статистики…' : snapshot ?
            'Данные на ' + displayDate(snapshot.generatedAt) + ' UTC' : 'Данные не загружены.');
    }

    function clearSummary() {
        snapshot = null;
        if (detailsWindow) detailsWindow.close();
        $('#dashboard-scope, #dashboard-comparison, #dashboard-range, #dashboard-session-note').empty();
        renderCoverage();
        renderMetrics();
        renderCharts();
    }

    function clearLive() {
        liveSnapshot = null;
        ['available', 'active', 'paused', 'banned'].forEach(function (key) {
            $('#dashboard-live-' + key).text('—');
        });
        $('#dashboard-live-updated').empty();
        $('#dashboard-live').attr({ 'aria-busy': 'false', 'data-state': 'error' });
    }

    function principal(token) {
        if (!token || !token.user || token.user.is_active === false) throw new api.ApiError('auth', 0);
        return JSON.stringify([String(token.user.id), token.user.is_superuser]);
    }

    function stopAuthentication(error) {
        if (authBlocked || disposed) return;
        authBlocked = true;
        window.clearInterval(liveTimer);
        Object.keys(requests).forEach(cancelRequest);
        if (error.kind === 'auth') {
            localStorage.removeItem('token');
            window.isAuth = null;
        }
        clearSummary();
        clearLive();
        setSummaryLoading(false);
        $('#dashboard-options-error, #dashboard-live-error, #dashboard-geo-error').prop('hidden', true);
        $('#dashboard-options-state, #dashboard-geo-state').empty();
        ['#dashboard-start', '#dashboard-end'].forEach(function (selector) {
            var picker = $(selector).data('kendoDateTimePicker');
            if (picker) picker.enable(false);
        });
        var userPicker = $('#dashboard-user').data('kendoDropDownList');
        if (userPicker) {
            userPicker.close();
            userPicker.dataSource.data([]);
            userPicker.value('');
            userPicker.enable(false);
        }
        var geoPicker = $('#dashboard-geo').data('kendoDropDownList');
        if (geoPicker) {
            geoPicker.close();
            geoPicker.dataSource.data([]);
            geoPicker.enable(false);
        }
        $('#dashboard-geo-retry').data('kendoButton').enable(false);
        $('#dashboard-apply').data('kendoButton').enable(false);
        showError(error);
        $('#dashboard-login').prop('hidden', false).text(error.kind === 'auth' ? 'Войти заново' : 'Обновить страницу')
            .off('click.dashboard').on('click.dashboard', function () {
                if (error.kind === 'auth') window.location.href = '/auth/';
                else window.location.reload();
            });
    }

    function ensureSession() {
        if (disposed || authBlocked) return false;
        try {
            if (principal(window.getToken()) !== identity) throw new api.ApiError('session_changed', 0);
            return true;
        } catch (error) {
            stopAuthentication(error instanceof api.ApiError ? error : new api.ApiError('auth', 0));
            return false;
        }
    }

    function handleAuthError(error) {
        if (['auth', 'session_changed', 'scope_mismatch'].indexOf(error.kind) === -1) return false;
        stopAuthentication(error);
        return true;
    }

    function renderSummary() {
        $('#dashboard-scope').text(snapshot.scopeLabel + ' · ' + rangeCaption() + ' · по пользователю журнала' +
            (snapshot.endAt === null ? ' · до текущего момента' : ''));
        $('#dashboard-comparison').text('Сравнение: ' + displayDate(snapshot.comparison.startAt) + ' — ' + displayDate(snapshot.comparison.endAt) + ' UTC');
        $('#dashboard-range').text(rangeCaption() + ' · ' + (snapshot.granularity === 'hour' ? 'по часам' : 'по дням'));
        $('#dashboard-session-note').text('За период завершено планировщиком: ' + number(snapshot.totals.autoFinished) + '.');
        renderCoverage();
        renderMetrics();
        renderCharts();
        resizeCharts();
    }

    function selectedGeo() {
        return {
            geo: selectedGeoKey.indexOf('geo:') === 0 ? selectedGeoKey.slice(4) : null,
            geoMissing: selectedGeoKey === 'missing'
        };
    }

    function geoItems(values) {
        var items = [
            { id: 'all', name: 'Все GEO' },
            { id: 'missing', name: 'Без GEO' }
        ];
        values.forEach(function (value) {
            items.push({ id: 'geo:' + value, name: value });
        });
        if (selectedGeoKey.indexOf('geo:') === 0 &&
                !items.some(function (item) { return item.id === selectedGeoKey; })) {
            items.push({ id: selectedGeoKey, name: selectedGeoKey.slice(4) });
        }
        return items;
    }

    function loadGeos() {
        if (!provider || !ensureSession()) return;
        var revision = cancelRequest('geos');
        var picker = $('#dashboard-geo').data('kendoDropDownList');
        picker.enable(false);
        $('#dashboard-geo-error').prop('hidden', true);
        $('#dashboard-geo-state').text('Загрузка списка…');
        requests.geos = provider.geos({ userId: selectedUserId });
        requests.geos.promise.then(function (data) {
            if (!requestCurrent('geos', revision) || !ensureSession()) return;
            picker.dataSource.data(geoItems(data.values));
            picker.value(selectedGeoKey);
            geosLoaded = true;
        }).catch(function (error) {
            if (!requestCurrent('geos', revision) || error.kind === 'aborted' || handleAuthError(error)) return;
            geosLoaded = false;
            picker.dataSource.data(geoItems([]));
            picker.value(selectedGeoKey);
            $('#dashboard-geo-error').prop('hidden', false).find('span')
                .text('Список GEO: ' + error.message);
        }).finally(function () {
            if (!requestCurrent('geos', revision)) return;
            requests.geos = null;
            $('#dashboard-geo-state').empty();
            if (!authBlocked && !disposed) picker.enable(true);
        });
    }

    function refreshLive(force) {
        if (!provider || !ensureSession() || (requests.live && !force)) return;
        var revision = cancelRequest('live');
        $('#dashboard-live').attr({ 'aria-busy': 'true', 'data-state': 'loading' });
        $('#dashboard-live-error').prop('hidden', true);
        if (!liveSnapshot) $('#dashboard-live-updated').text('Загрузка…');
        requests.live = provider.live($.extend({ userId: selectedUserId }, selectedGeo()));
        requests.live.promise.then(function (data) {
            if (!requestCurrent('live', revision) || !ensureSession()) return;
            liveSnapshot = data;
            ['available', 'active', 'paused', 'banned'].forEach(function (key) {
                $('#dashboard-live-' + key).text(number(data[key]));
            });
            $('#dashboard-live-updated').text('Обновлено ' + displayDate(data.asOf) + ' UTC · ' + api.geoLabel(selectedGeo()));
            $('#dashboard-live').attr('data-state', 'ready');
        }).catch(function (error) {
            if (!requestCurrent('live', revision) || error.kind === 'aborted' || handleAuthError(error)) return;
            if (error.kind === 'forbidden' || error.kind === 'not_found') clearLive();
            $('#dashboard-live').attr('data-state', liveSnapshot ? 'stale' : 'error');
            if (!liveSnapshot) $('#dashboard-live-updated').text('Данные недоступны');
            $('#dashboard-live-error').prop('hidden', false).find('span').text(error.message +
                (liveSnapshot ? ' Показан последний полученный срез: ' + displayDate(liveSnapshot.asOf) + ' UTC.' : ''));
        }).finally(function () {
            if (!requestCurrent('live', revision)) return;
            requests.live = null;
            $('#dashboard-live').attr('aria-busy', 'false');
        });
    }

    function refresh(forceLive) {
        if (!provider || !ensureSession()) return;
        if (currentUser.is_superuser && !usersLoaded && !requests.users) loadUsers();
        var userPicker = $('#dashboard-user').data('kendoDropDownList');
        var userId = userPicker ? userPicker.value() || null : null;
        var geoPicker = $('#dashboard-geo').data('kendoDropDownList');
        var changedUser = String(userId) !== String(selectedUserId);
        if (changedUser) {
            cancelRequest('geos');
            geosLoaded = false;
            geoPicker.dataSource.data([
                { id: 'all', name: 'Все GEO' },
                { id: 'missing', name: 'Без GEO' }
            ]);
            geoPicker.value('all');
        }
        var geoKey = geoPicker.value() || 'all';
        var changedScope = changedUser || geoKey !== selectedGeoKey;
        if (changedScope) {
            selectedUserId = userId;
            selectedGeoKey = geoKey;
            cancelRequest('summary');
            cancelRequest('live');
            clearSummary();
            clearLive();
        }
        if (changedUser || forceLive || (!geosLoaded && !requests.geos)) loadGeos();
        var next;
        try {
            next = api.validateRange($.extend({
                startAt: readDate('#dashboard-start', false),
                endAt: readDate('#dashboard-end', true),
                userId: selectedUserId
            }, selectedGeo()), new Date());
        } catch (error) {
            cancelRequest('summary');
            summaryKey = null;
            setSummaryLoading(false);
            showError(error, true);
            if (changedScope || !liveSnapshot || forceLive) refreshLive(Boolean(changedScope || forceLive));
            return;
        }
        var key = JSON.stringify(next);
        if (requests.summary && summaryKey === key && !forceLive) return;
        var revision = cancelRequest('summary');
        summaryKey = key;
        if (detailsWindow) detailsWindow.close();
        $('#dashboard-error').prop('hidden', true).empty();
        setSummaryLoading(true);
        requests.summary = provider.summary(next);
        requests.summary.promise.then(function (data) {
            if (!requestCurrent('summary', revision) || !ensureSession()) return;
            snapshot = data;
            renderSummary();
        }).catch(function (error) {
            if (!requestCurrent('summary', revision) || error.kind === 'aborted' || handleAuthError(error)) return;
            if (error.kind === 'forbidden' || error.kind === 'not_found') {
                clearSummary();
            }
            showError(error, error.kind === 'validation' || error instanceof RangeError);
        }).finally(function () {
            if (!requestCurrent('summary', revision)) return;
            requests.summary = null;
            summaryKey = null;
            setSummaryLoading(false);
        });
        if (changedScope || !liveSnapshot || forceLive) refreshLive(Boolean(changedScope || forceLive));
    }

    function loadUsers() {
        if (!provider || !currentUser.is_superuser || !ensureSession()) return;
        var revision = cancelRequest('users');
        var picker = $('#dashboard-user').data('kendoDropDownList');
        picker.enable(false);
        $('#dashboard-options-error').prop('hidden', true);
        $('#dashboard-options-state').text('Загрузка списка…');
        requests.users = provider.users();
        requests.users.promise.then(function (users) {
            if (!requestCurrent('users', revision) || !ensureSession()) return;
            if (selectedUserId && !users.some(function (user) { return user.id === String(selectedUserId); })) {
                users.push({ id: String(selectedUserId), name: 'Недоступный пользователь #' + selectedUserId });
            }
            picker.dataSource.data(users);
            picker.value(selectedUserId || '');
            usersLoaded = true;
            picker.enable(true);
            $('#dashboard-options-state').empty();
        }).catch(function (error) {
            if (!requestCurrent('users', revision) || error.kind === 'aborted' || handleAuthError(error)) return;
            usersLoaded = false;
            $('#dashboard-options-state').empty();
            $('#dashboard-options-error').prop('hidden', false).find('span').text('Список пользователей: ' + error.message);
        }).finally(function () {
            if (requestCurrent('users', revision)) requests.users = null;
        });
    }

    function demoProvider() {
        var mock = window.DashboardMock;
        var demoUser = $.extend({}, currentUser, {
            name: currentUser.name || currentUser.login || 'Пользователь ' + currentUser.id
        });
        function local(build) {
            var aborted = false;
            return { promise: Promise.resolve().then(function () {
                if (aborted) throw new api.ApiError('aborted', 0);
                return build();
            }), abort: function () { aborted = true; } };
        }
        return {
            summary: function (query) { return local(function () {
                var now = new Date();
                var data = mock.build($.extend({}, query, { currentUser: demoUser, now: now }));
                data.generatedAt = now.toISOString();
                data.scopeLabel += ' · ' + api.geoLabel(query);
                return data;
            }); },
            live: function (query) { return local(function () {
                var now = new Date();
                var users = mock.createUsers(demoUser);
                var owner = users.filter(function (user) { return user.id === query.userId; })[0];
                return $.extend(mock.live($.extend({}, query, { currentUser: demoUser, now: now })), {
                    asOf: now.toISOString(), scopeLabel: owner ? owner.name : currentUser.is_superuser ? 'Все пользователи' : users[0].name
                });
            }); },
            geos: function (query) { return local(function () {
                return mock.geos($.extend({}, query, { currentUser: demoUser, now: new Date() }));
            }); },
            users: function () { return local(function () { return mock.createUsers(demoUser); }); }
        };
    }

    function updatePickerMaximum() {
        var maximum = pickerDate(new Date().toISOString());
        ['#dashboard-start', '#dashboard-end'].forEach(function (selector) {
            var picker = $(selector).data('kendoDateTimePicker');
            if (picker) picker.max(maximum);
        });
    }

    window.initDashboard = function () {
        if (!window.isAuth || !window.isAuth.user) return;
        try {
            var token = window.getToken();
            identity = principal(token);
            currentUser = token.user;
            colors = badgeColors();
            var startAt = new Date().toISOString().slice(0, 10) + 'T00:00:00.000Z';
            ['#dashboard-start', '#dashboard-end'].forEach(function (selector) {
                var popupOpen = false;
                $(selector).kendoDateTimePicker({
                    format: 'dd.MM.yyyy HH:mm', timeFormat: 'HH:mm', parseFormats: ['dd.MM.yyyy HH:mm'], interval: 30,
                    value: selector === '#dashboard-start' ? pickerDate(startAt) : null,
                    min: new Date(1900, 0, 1), max: pickerDate(new Date().toISOString()),
                    open: function () { popupOpen = true; },
                    close: function () { popupOpen = false; },
                    change: function () {
                        if (popupOpen) delete draftDates[this.element.attr('id')];
                        refresh();
                    }
                });
                $(selector).on('focus.dashboard', updatePickerMaximum).on('input.dashboard', function () {
                    draftDates[this.id] = this.value;
                }).on('blur.dashboard', function () {
                    if (Object.prototype.hasOwnProperty.call(draftDates, this.id)) {
                        this.value = draftDates[this.id];
                        delete draftDates[this.id];
                        refresh();
                    }
                });
            });
            $('#dashboard-apply').kendoButton({ icon: 'reload', click: function () { refresh(true); } });
            $('#dashboard-options-retry').kendoButton({ click: loadUsers });
            $('#dashboard-geo-retry').kendoButton({ click: loadGeos });
            $('#dashboard-live-retry').kendoButton({ click: function () { refreshLive(true); } });
            $('#dashboard-login').kendoButton();
            $('#dashboard-geo').kendoDropDownList({
                dataSource: geoItems([]), dataTextField: 'name', dataValueField: 'id',
                value: 'all', filter: 'contains',
                template: '#: name #', valueTemplate: '#: name #',
                change: function () { refresh(); }
            });
            if (currentUser.is_superuser) {
                $('#dashboard-user-filter').prop('hidden', false);
                $('#dashboard-user').kendoDropDownList({
                    dataSource: [], dataTextField: 'name', dataValueField: 'id', enable: false,
                    optionLabel: 'Все пользователи', filter: 'contains',
                    template: '#: name #', valueTemplate: '#: name #',
                    change: function () { refresh(); }
                });
            } else {
                $('#dashboard-own-scope').prop('hidden', false);
            }
            $('#dashboard-metrics').on('click', '[data-metric]', function () { openMetric($(this).attr('data-metric')); });
            $(window).on('resize.dashboard', resizeCharts);
            if (window.ResizeObserver) {
                resizeObserver = new window.ResizeObserver(resizeCharts);
                resizeObserver.observe(document.getElementById('dashboard-content'));
            }
            clearSummary();
            clearLive();
            $('#dashboard-source').text(demo ? 'ДЕМО: вымышленные данные · API статистики не используется' : 'Статистика сервиса · UTC');
            function start() {
                if (disposed) return;
                provider = demo ? demoProvider() : api.create({ baseUrl: window.api_base_url, getToken: window.getToken });
                refresh();
                liveTimer = window.setInterval(function () { refreshLive(); }, 60000);
            }
            if (demo) {
                demoScript = $.getScript('/dashboard/js/mock_data.js').done(start).fail(function () {
                    if (!disposed) showError(new Error('Не удалось загрузить демонстрационные данные.'));
                });
            } else start();
            $(window).on('storage.dashboard', function (event) {
                if (!event.originalEvent.key || event.originalEvent.key === 'token') ensureSession();
            });
            $(window).on('pagehide.dashboard', function () {
                disposed = true;
                Object.keys(requests).forEach(cancelRequest);
                if (demoScript) demoScript.abort();
                window.clearInterval(liveTimer);
                window.clearTimeout(resizeTimer);
                if (resizeObserver) resizeObserver.disconnect();
            });
            $(window).on('pageshow.dashboard', function (event) {
                if (!event.originalEvent.persisted || !disposed) return;
                if (authBlocked || !provider) { window.location.reload(); return; }
                disposed = false;
                if (resizeObserver) resizeObserver.observe(document.getElementById('dashboard-content'));
                refresh(true);
                liveTimer = window.setInterval(function () { refreshLive(); }, 60000);
            });
        } catch (error) {
            showError(error);
        }
    };

    $(function () { window.initDashboard(); });
})(window, jQuery);
