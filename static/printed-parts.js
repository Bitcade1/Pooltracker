(() => {
    const select = document.getElementById('part_select');
    const links = document.querySelectorAll('.part-link');
    const status = document.getElementById('status-display');
    const savedButton = document.getElementById('saved-quick-add');

    function syncPart() {
        const part = select.value;
        const { count, status: message, level, quickAdd } = select.selectedOptions[0].dataset;
        document.querySelectorAll('.selected-part-field').forEach(field => { field.value = part; });
        document.getElementById('count-display').textContent = count;
        status.textContent = message;
        status.className = 'status ' + level;
        savedButton.hidden = !quickAdd;
        savedButton.textContent = quickAdd ? 'Add +' + quickAdd + ' (saved)' : '';
        document.getElementById('saved_quick_amount').value = quickAdd;
        document.getElementById('preset-value').textContent = quickAdd ? '+' + quickAdd : 'Not set';
        document.getElementById('quick-add-part-name').textContent = part;

        for (const link of links) {
            if (link.dataset.part === part) link.setAttribute('aria-current', 'true');
            else link.removeAttribute('aria-current');
        }
        const url = new URL(window.location.href);
        url.searchParams.set('selected', part);
        window.history.replaceState(null, '', url);
    }

    select.addEventListener('change', syncPart);
    select.disabled = false;
    window.addEventListener('pageshow', syncPart);
    for (const link of links) {
        link.addEventListener('click', event => {
            if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
            event.preventDefault();
            select.value = link.dataset.part;
            syncPart();
            select.focus({ preventScroll: true });
            document.querySelector('.selection').scrollIntoView({ block: 'start' });
        });
    }

    const search = document.getElementById('part-search');
    const groups = document.querySelectorAll('.part-group');
    let filtering = false;
    function filterInventory() {
        const query = search.value.toLowerCase().trim();
        const words = query.split(/\s+/);
        let total = 0;
        for (const group of groups) {
            if (!filtering) group.dataset.wasOpen = group.open;
            let matches = 0;
            for (const link of group.querySelectorAll('.part-link')) {
                const name = link.dataset.part.toLowerCase();
                const show = words.every(word => name.includes(word));
                link.closest('tr').hidden = !show;
                if (show) matches++;
            }
            group.querySelector('.badge').textContent = matches + (matches === 1 ? ' part' : ' parts');
            group.hidden = matches === 0;
            group.open = query ? matches > 0 : group.dataset.wasOpen === 'true';
            total += matches;
        }
        filtering = Boolean(query);
        document.getElementById('no-results').hidden = total > 0;
    }
    search.parentElement.hidden = false;
    search.addEventListener('input', filterInventory);
    window.addEventListener('pageshow', filterInventory);

    const toggle = document.getElementById('parts-log-toggle');
    toggle.addEventListener('click', () => {
        const open = toggle.getAttribute('aria-expanded') !== 'true';
        toggle.setAttribute('aria-expanded', open);
        document.getElementById('parts-log-content').style.display = open ? 'block' : 'none';
    });
})();
