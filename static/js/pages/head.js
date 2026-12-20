document.addEventListener('DOMContentLoaded', function(){
    const path = window.location.pathname;
    const heads = document.querySelectorAll('.header-box-title');

    let index = 1; // 默认（Pathogens），作为后备

    // 按优先级顺序匹配（下标与 head.html 中 .header-box-title 的出现顺序一致）
    if (path === '/') {
        index = 0; // 首页
    } else if (path.startsWith('/pathogens') || path.startsWith('/amr')
        || path.startsWith('/vf') || path.startsWith('/epitope')) {
        index = 2; // Pathogens 下拉（含 AMR / Virulence / Epitopes）
    } else if (path.startsWith('/ppi') || path.startsWith('/dti') || path.startsWith('/interactions')) {
        index = 3; // Interactions
    } else if (path.startsWith('/host')) {
        index = 1; // Hosts
    } else if (path.startsWith('/amp')) {
        index = 4; // AMP
    } else if (path.startsWith('/tools')) {
        index = 5; // Tools
    } else if (path.startsWith('/about')) {
        index = 6; // About
    }

    if (heads[index]) {
        heads[index].style.fontWeight = 'bold';
    }
});
