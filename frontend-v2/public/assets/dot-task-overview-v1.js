(() => {
  if (!['127.0.0.1', 'localhost'].includes(location.hostname) || location.port !== '3021') return;
  const url = 'http://' + location.hostname + ':9137/';
  function place() {
    const sidebar = document.querySelector('.app-layout .sidebar');
    const tasks = document.querySelector('.app-layout .tasks-page .tasks-actions');
    const cmd = document.querySelector('.app-layout .command-center .header-actions');
    for (const [host, name] of [[sidebar,'menu'],[tasks,'tasks'],[cmd,'command']]) {
      if (!host || host.querySelector('[data-dot-tasks="'+name+'"]')) continue;
      const link = document.createElement('a');
      link.dataset.dotTasks = name;
      link.href = url; link.target = '_blank'; link.rel='noopener noreferrer';
      link.textContent = 'Dot 任务总览';
      link.style.cssText = name === 'menu'
        ? 'display:block;padding:9px 13px;margin:6px 10px;color:#a8defc;border:1px solid #395674;border-radius:8px;flex-shrink:0'
        : 'display:inline-block;padding:7px 10px;color:inherit;border:1px solid #6887a7;border-radius:6px;white-space:nowrap';
      host.prepend(link);
    }
  }
  new MutationObserver(place).observe(document.body,{childList:true,subtree:true});
  place();
})();
