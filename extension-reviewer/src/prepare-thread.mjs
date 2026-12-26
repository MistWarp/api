import {parentPort, workerData} from 'node:worker_threads';
import prepare from './prepare.mjs';

parentPort.postMessage(prepare(workerData));
