(() => {
    const shortcuts = document.querySelector('.work-shortcuts');
    if (shortcuts) {
        document.addEventListener('click', event => {
            if (!shortcuts.contains(event.target)) shortcuts.open = false;
        });
        shortcuts.addEventListener('keydown', event => {
            if (event.key === 'Escape') {
                shortcuts.open = false;
                shortcuts.querySelector('summary').focus();
            }
        });
    }

    // Filter only existing rows. Hidden fields and their values still submit together.
    document.querySelectorAll('[data-search-table]').forEach(input => {
        const table = document.getElementById(input.dataset.searchTable);
        const feedback = input.parentElement.querySelector('output');
        function filterRows() {
            const words = input.value.trim().toLowerCase().split(/\s+/);
            let found = 0;
            for (const row of table.tBodies[0].rows) {
                const label = row.cells[0].textContent.toLowerCase();
                row.hidden = !words.every(word => label.includes(word));
                if (!row.hidden) found++;
            }
            feedback.textContent = found + (found === 1 ? ' result' : ' results');
        }
        input.parentElement.hidden = false;
        input.addEventListener('input', filterRows);
        filterRows();
    });
})();
