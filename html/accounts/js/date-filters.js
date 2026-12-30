(function (window, $) {
    'use strict';

    const DAY = 86400000;
    const DATE_FORMAT = 'dd.MM.yyyy';
    const PERIODS = [
        { value: '1', text: 'Last 24 hours' },
        { value: '3', text: 'Last 3 days' },
        { value: '7', text: 'Last 7 days' },
        { value: 'month', text: 'Past month' },
        { value: 'custom', text: 'Custom range' }
    ];

    // Kendo displays local dates. Preserve the calendar day in both directions.
    function pickerDate(utc) {
        return utc && new Date(utc.getUTCFullYear(), utc.getUTCMonth(), utc.getUTCDate());
    }

    function utcDate(picker) {
        const date = kendo.parseExactDate(picker.element.val().trim(), DATE_FORMAT);
        if (!date || date < picker.min() || date > picker.max()) return null;
        return new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()));
    }

    function startFor(period, end) {
        if (period !== 'month') return new Date(end.getTime() - Number(period) * DAY);
        // Preserve the UTC time and clamp March 31 to the last day of February.
        const start = new Date(end);
        start.setUTCDate(0);
        start.setUTCDate(Math.min(end.getUTCDate(), start.getUTCDate()));
        return start;
    }

    // Keep nested groups (including status filters) when replacing one range.
    function withoutField(node, field) {
        if (!node || node.field === field) return null;
        if (!node.filters) return node;
        const filters = node.filters.map(child => withoutField(child, field)).filter(Boolean);
        return filters.length ? { logic: node.logic, filters } : null;
    }

    function init(e) {
        const field = e.field;
        if (field !== 'created_at' && field !== 'updated_at') return;
        const source = e.sender.dataSource;
        const menu = $(`
            <div class="k-filter-menu-container account-date-filter">
                <label class="k-filter-help-text" for="${field}-period">Period (UTC)</label>
                <input id="${field}-period" class="date-period" />
                <div class="account-custom-range" hidden>
                    <label for="${field}-from">From</label>
                    <input id="${field}-from" class="date-from" placeholder="DD.MM.YYYY" />
                    <label for="${field}-to">Through</label>
                    <input id="${field}-to" class="date-to" placeholder="DD.MM.YYYY" />
                </div>
                <div class="k-text-error" role="alert"></div>
                <div class="k-action-buttons">
                    <button type="button" class="date-apply">Filter</button>
                    <button type="button" class="date-clear">Clear</button>
                </div>
            </div>`);
        kendo.destroy(e.container.children());
        e.container.empty().append(menu);
        const popup = e.container.data('kendoPopup');
        const error = menu.find('[role="alert"]');
        let applied = '1';

        function showRange() {
            menu.find('.account-custom-range').prop('hidden', period.value() !== 'custom');
            error.empty();
        }

        const period = menu.find('.date-period').kendoDropDownList({
            animation: false,
            dataSource: PERIODS,
            dataTextField: 'text',
            dataValueField: 'value',
            valuePrimitive: true,
            change: showRange
        }).data('kendoDropDownList');
        const dateOptions = {
            format: DATE_FORMAT,
            parseFormats: [DATE_FORMAT],
            change: () => error.empty()
        };
        const from = menu.find('.date-from').kendoDatePicker(dateOptions).data('kendoDatePicker');
        const to = menu.find('.date-to').kendoDatePicker(dateOptions).data('kendoDatePicker');
        menu.on('input', '.date-from, .date-to', () => error.empty());
        menu.find('.date-apply').kendoButton({
            themeColor: 'primary',
            click: submit
        });
        menu.find('.date-clear').kendoButton({ click: () => apply(null) });

        function apply(range) {
            const other = withoutField(source.filter(), field);
            const filters = !other ? [] : other.logic === 'and' ? other.filters : [other];
            if (range) filters.push(...range);
            source.filter({ logic: 'and', filters });
            popup.close();
        }

        function submit() {
            const custom = period.value() === 'custom';
            const end = custom ? utcDate(to) : new Date();
            const start = custom ? utcDate(from) : startFor(period.value(), end);
            if (!start || !end) {
                error.text('Enter both dates in DD.MM.YYYY format.');
                return;
            }
            if (start > end) {
                error.text('Enter dates in chronological order.');
                return;
            }
            applied = period.value();
            // Exclude next midnight to include sub-millisecond timestamps.
            apply([
                { field, operator: 'gte', value: start },
                { field, operator: 'lt', value: custom ? new Date(+end + DAY) : end }
            ]);
        }

        // Sync before the opening animation. filterMenuOpen fires after it,
        // which would overwrite edits made while the menu is appearing.
        popup.bind('open', function () {
            const bounds = {};
            function read(node) {
                if (!node) return;
                if (node.filters) node.filters.forEach(read);
                else if (node.field === field) bounds[node.operator] = node.value;
            }
            read(source.filter());
            from.value(pickerDate(bounds.gte || null));
            to.value(pickerDate(bounds.lt ? new Date(+bounds.lt - 1) : null));
            period.value(bounds.gte ? applied : '1');
            showRange();
        });
    }

    window.accountDateFilters = {
        init,
        format(value) {
            return value ? value.toISOString().slice(0, 19).replace('T', ' ') : '';
        }
    };
}(window, window.jQuery));
