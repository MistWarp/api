import {Worker} from 'node:worker_threads';

const TOO_COMPLEX = {denied: 'The code is too large or too deeply nested to review.'};

const prepareSafely = (submission, timeout = 60000) => new Promise(resolve => {
    const thread = new Worker(new URL('./prepare-thread.mjs', import.meta.url), {
        workerData: submission, env: {}, resourceLimits: {maxOldGenerationSizeMb: 1024, stackSizeMb: 4}
    });
    const finish = result => {
        clearTimeout(timer);
        thread.terminate();
        resolve(result);
    };
    const timer = setTimeout(() => finish(TOO_COMPLEX), timeout);
    thread.once('message', finish);
    thread.once('error', () => finish(TOO_COMPLEX));
    thread.once('exit', () => finish(TOO_COMPLEX));
});

export default prepareSafely;
