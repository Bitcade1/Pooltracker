(() => {
    const search = document.querySelector('.menu-search');
    const input = search.querySelector('input');
    const clear = search.querySelector('button');
    const status = document.getElementById('search-status');
    const sections = Array.from(document.querySelectorAll('.menu-section'), panel => ({
        panel,
        title: panel.querySelector('.section-title').textContent.toLowerCase(),
        count: panel.querySelector('.page-count'),
        links: Array.from(panel.querySelectorAll('.menu-link')),
    }));
    let searching = false;

    function filterMenu() {
        const query = input.value.trim().toLowerCase();
        const words = query.split(/\s+/);
        let total = 0;
        for (const section of sections) {
            const {panel, title, count, links} = section;
            if (!searching) section.wasOpen = panel.open;
            let matches = 0;
            for (const link of links) {
                const text = title + ' ' + link.textContent.toLowerCase();
                link.hidden = !words.every(word => text.includes(word));
                if (!link.hidden) matches++;
            }
            count.textContent = matches === 1 ? '1 page' : matches + ' pages';
            panel.hidden = !matches;
            panel.open = query ? matches > 0 : section.wasOpen;
            total += matches;
        }
        searching = Boolean(query);
        clear.hidden = !input.value;
        status.textContent = !query ? '' : total === 0 ? 'No matching pages. Try another search.'
            : total === 1 ? '1 matching page' : total + ' matching pages';
    }

    input.addEventListener('input', filterMenu);
    clear.addEventListener('click', () => {
        input.value = '';
        filterMenu();
        input.focus();
    });
    input.addEventListener('keydown', event => {
        if (event.key === 'Escape') clear.click();
        if (event.key === 'Enter' && searching) {
            const results = document.querySelectorAll('.menu-link:not([hidden])');
            if (results.length === 1) results[0].click();
        }
    });
    search.hidden = false;
    window.addEventListener('pageshow', filterMenu);
})();
